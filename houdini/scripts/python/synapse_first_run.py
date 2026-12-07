"""Open the Synapse panel once, on the first interactive Houdini launch.

Houdini runs every ``pythonX.Ylibs/uiready.py`` on the Houdini path after the
UI is ready, in interactive sessions only. SYNAPSE's ``uiready.py`` calls
:func:`schedule`, which does nothing after the first time:

* A marker file records that the first launch has happened. It is written
  BEFORE the panel opens, so a failure while opening can never repeat on every
  launch.
* Someone who has used the panel before (panel settings already exist) is not
  surprised by a new pane after an upgrade: the marker is written and nothing
  opens.
* ``SYNAPSE_NO_FIRST_RUN=1`` turns it off. ``SYNAPSE_FIRST_RUN_MARKER`` points
  the marker elsewhere, for an isolated check.

On that one launch it opens the panel the way the shelf button does, docked
beside the Network Editor, and adds the Synapse shelf tab to the
"Create and Refine" shelf set if it is not there yet. Nothing here raises:
startup must never fail because of SYNAPSE.
"""
import os

MARKER_NAME = "first_run_panel.done"
SHELF_NAME = "synapse"
SHELF_SET = "shelf_set_1"  # "Create and Refine", Houdini's default shelf set


def _synapse_dir():
    return os.path.join(os.path.expanduser("~"), ".synapse")


def marker_path():
    return os.environ.get("SYNAPSE_FIRST_RUN_MARKER") or os.path.join(_synapse_dir(), MARKER_NAME)


def settings_path():
    return os.environ.get("SYNAPSE_PANEL_SETTINGS") or os.path.join(_synapse_dir(), "panel_settings.json")


def _write_marker(path, reason):
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(reason + "\n")
        return True
    except OSError:
        return False


def decide(marker, settings, environ=None):
    """Return why the panel should not open, or None when it should."""
    environ = os.environ if environ is None else environ
    if environ.get("SYNAPSE_NO_FIRST_RUN", "").strip().lower() in {"1", "true", "yes", "on"}:
        return "turned off"
    if os.path.exists(marker):
        return "already done"
    if os.path.exists(settings):
        return "panel used before"
    return None


def add_shelf_tab(hou):
    """Add the Synapse shelf to the default shelf set. Returns what happened."""
    shelf = hou.shelves.shelves().get(SHELF_NAME)
    shelf_set = hou.shelves.shelfSets().get(SHELF_SET)
    if shelf is None or shelf_set is None:
        return "not found"
    current = tuple(shelf_set.shelves())
    if any(s.name() == SHELF_NAME for s in current):
        return "already there"
    shelf_set.setShelves(current + (shelf,))
    return "added"


def open_first_run(hou, open_panel):
    """The deferred half: open the panel, then show the shelf tab."""
    try:
        open_panel()
    except Exception:
        pass
    try:
        add_shelf_tab(hou)
    except Exception:
        pass


def schedule(hou=None, defer=None, open_panel=None, marker=None, settings=None, environ=None):
    """Called from uiready.py. Returns a short reason string, never raises."""
    try:
        if hou is None:
            import hou  # noqa: PLC0415 - only inside Houdini
        if not hou.isUIAvailable():
            return "no UI"
        marker = marker or marker_path()
        reason = decide(marker, settings or settings_path(), environ)
        if reason == "panel used before":
            _write_marker(marker, reason)
        if reason is not None:
            return reason
        if not _write_marker(marker, "opened"):
            return "marker not writable"
        if open_panel is None:
            import synapse_shelf  # noqa: PLC0415 - the shelf button's own code
            open_panel = synapse_shelf.open_panel
        if defer is None:
            import hdefereval  # noqa: PLC0415
            defer = hdefereval.executeDeferred
        defer(lambda: open_first_run(hou, open_panel))
        return "scheduled"
    except Exception:
        return "error"
