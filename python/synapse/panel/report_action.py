"""``/report``: a written report on the open scene, with no model call.

The part with no Qt in it: the words, the read on Houdini's main thread, and
the file. ``synapse_panel`` owns the threading. The report's content is
``server/scene_report``.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

SIGNED = "SYNAPSE's scene report · no model request"
BUSY = "A task is still running. Wait for it to finish, or stop it, then ask for the report."
RUNNING = "Still reading the scene."
READING = "Reading every level of the scene. Houdini may pause for up to 10 seconds."

HISTORY_ASK = "Report on this scene."
HISTORY_NOTE = ("\n\n(Written by the panel with no model call. It describes the scene when it "
                "ran; later edits are not in it.)")


def read_scene() -> Dict[str, Any]:
    """The report, read on Houdini's main thread. Call it from there."""
    import hou

    from synapse.server import introspection, scene_report
    from synapse.server.long_operation import long_operation
    path = hou.hipFile.path()
    scene = {"file": path, "name": os.path.basename(path),
             "new_file": getattr(hou.hipFile, "isNewFile", lambda: False)() is True,
             "unsaved": hou.hipFile.hasUnsavedChanges() is True,
             "build": hou.applicationVersionString(),
             "frames": tuple(hou.playbar.frameRange()),
             "read_at": time.strftime("%Y-%m-%d %H:%M")}
    with long_operation("SYNAPSE: reading the scene for a report") as op:
        count = 0

        def tick() -> None:
            nonlocal count
            count += 1
            if count % 200 == 0:
                op.step(None, "%d nodes" % count)
        return scene_report.gather(hou.node("/"), introspection._node_issues, scene, tick)


def folder() -> Path:
    return Path.home() / ".synapse" / "reports"


def save(report: Dict[str, Any], where: Optional[Path] = None) -> Path:
    """Write the full report beside SYNAPSE's other files, never in the show's
    folders, under a name no earlier report has."""
    from synapse.server import scene_report
    where = where or folder()
    where.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(report["scene"].get("name") or "scene")[0])
    stem = "%s_%s" % (name[:80] or "scene", time.strftime("%Y%m%d-%H%M%S"))
    text = scene_report.as_html(report)
    for n in range(1, 100):
        path = where / (stem + ("" if n == 1 else "_%d" % n) + ".html")
        try:
            with open(path, "x", encoding="utf-8") as handle:
                handle.write(text)
            return path
        except FileExistsError:
            continue
    raise FileExistsError(str(where / stem))


def make(run_on_main) -> str:
    """The answer for the chat. Runs OFF the Qt thread; only the read is on it.
    A report that cannot be saved is still shown, and says so."""
    from synapse.core.timeouts import timeout_for
    from synapse.server import scene_report
    report = run_on_main(read_scene, timeout=timeout_for("inspect_scene"))
    try:
        return scene_report.chat_text(report, str(save(report)))
    except OSError as exc:
        return scene_report.chat_text(report) + "\n\nThe full report could not be saved: %s" % exc


def error_text(exc: BaseException) -> str:
    if type(exc).__name__ == "OperationCancelled":
        return "Scene report: cancelled. Nothing was changed."
    if type(exc).__name__ == "SceneLeft":
        return "Scene report: stopped, because another scene was opened. Ask again for a report of this one."
    return "Scene report: the scene could not be read: %s" % (str(exc) or type(exc).__name__)
