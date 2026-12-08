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
beside the Network Editor. The Synapse shelf tab is not added here: the
package's own toolbar/synapse.shelf carries a shelfSetEdit. Houdini still saves
the applied edit into the user's own shelf settings, so an uninstall leaves an
empty "synapse" tab to remove by hand (seen live on 22.0.400). Nothing here raises: startup must never
fail because of SYNAPSE.
"""
import os

MARKER_NAME = "first_run_panel.done"


def _synapse_dir():
    return os.path.join(os.path.expanduser("~"), ".synapse")


def marker_path():
    return os.environ.get("SYNAPSE_FIRST_RUN_MARKER") or os.path.join(_synapse_dir(), MARKER_NAME)


def _package_root():
    # <root>/houdini/scripts/python/synapse_first_run.py -> <root>
    here = os.path.abspath(__file__)
    for _ in range(4):
        here = os.path.dirname(here)
    return here


def settings_path():
    """The panel's settings file, found the way python/synapse/panel/settings.py
    finds it: SYNAPSE_PANEL_SETTINGS (Setup sets it), else <package root>/.synapse.
    The home folder is kept as a last fallback for older layouts."""
    override = os.environ.get("SYNAPSE_PANEL_SETTINGS", "").strip()
    if override:
        return override
    in_package = os.path.join(_package_root(), ".synapse", "panel_settings.json")
    if os.path.exists(in_package):
        return in_package
    return os.path.join(_synapse_dir(), "panel_settings.json")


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


def open_first_run(hou, open_panel):
    """The deferred half: open the panel. Never raises."""
    try:
        open_panel()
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
