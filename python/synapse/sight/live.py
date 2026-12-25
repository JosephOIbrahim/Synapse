"""The shot Solaris shows right now, for the receipt after a change. No Qt.

``read`` finds the LOP network the change was in, takes the stage of the node on display
there and hands it to ``shot.read`` on Houdini's main thread. It sets nothing and moves
nothing. It asks only for the stage of the displayed node, which Houdini works out for
its own viewer anyway, and not at all while Houdini is set to manual update.
``SYNAPSE_SHOT_FACTS=0`` in Houdini's environment turns it off.
"""
from __future__ import annotations

import logging
import os
import threading
import time

from . import shot

logger = logging.getLogger(__name__)

ENV_VAR = "SYNAPSE_SHOT_FACTS"
WAIT = 10.0                # for Houdini's main thread to be free
SLOW_MS = 1000.0
SLOW_READS = 2
SLOW = "reading this scene held up Houdini twice, so SYNAPSE stops reading it for this session"
MANUAL = "Houdini is set to manual update"

_lock = threading.Lock()
_slow = 0


def enabled() -> bool:
    """On unless the switch says off, like the Solaris setups."""
    return os.environ.get(ENV_VAR, "").strip().lower() not in ("0", "false", "off", "no")


def scene() -> "str | None":
    """The open scene file, or None when Houdini was too busy to say. Never raises."""
    try:
        import hou

        from ..scene_recipes.reader import scene_path
        from ..server.main_thread import run_on_main
        return run_on_main(lambda: scene_path(hou), timeout=WAIT, record_stall=False, label="shot_scene_read")
    except Exception:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the scene's path could not be read", exc_info=True)
        return None


def read(paths=(), scene="") -> "shot.Shot | None":
    """The ``Shot`` around the changed node ``paths``, or None when there is none to read:
    the change was outside Solaris, or nothing is on display there. Without paths, the
    shot in /stage. With ``scene``, None too when that is not the open file. Never raises."""
    if not enabled() or _slow > SLOW_READS:
        return None
    if _slow == SLOW_READS:
        _count(True)               # say so once
        return shot.Shot(why=SLOW)
    try:
        import hou

        from ..server.main_thread import run_on_main
        return run_on_main(lambda: _read(hou, tuple(paths or ("/stage",)), scene), timeout=WAIT, record_stall=False,
                           label="shot_facts_read")
    except Exception:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the shot could not be read", exc_info=True)
        return shot.Shot(why="Houdini was busy or did not answer")


def _count(slow) -> None:
    global _slow
    with _lock:
        _slow += bool(slow)


def _read(hou, paths, scene):
    from ..scene_recipes.reader import scene_path
    if scene and scene_path(hou) != scene:
        return None
    network = next((n for n in (_network(hou, p) for p in paths) if n is not None), None)
    node = network.displayNode() if network is not None else None
    if node is None:
        return None
    if hou.updateModeSetting() == hou.updateMode.Manual:
        return shot.Shot(why=MANUAL)
    # Timed here, on the main thread: asking for the stage can cook it, and a caller that
    # stopped waiting must still count the hold.
    began = time.perf_counter()
    try:
        stage = node.stage()
        if node.errors():
            return shot.Shot(why="%s has an error" % node.path())
        if not stage:
            return None
        return shot.read(stage, frame=hou.frame(), loaded=_loaded(network))
    finally:
        _count((time.perf_counter() - began) * 1000.0 > SLOW_MS)


def _network(hou, path):
    """The outermost LOP network at or above ``path``, which may be gone by now."""
    found, parts = None, [p for p in path.split("/") if p]
    for count in range(1, len(parts) + 1):
        node = hou.node("/" + "/".join(parts[:count]))
        if node is None:
            break
        kind = node.childTypeCategory()
        if kind is not None and kind.name() == "Lop":
            found = node
            break
    return found


def _loaded(network):
    """Whether the viewport shows a payload. None when it shows them all."""
    masks = network.viewportLoadMasks()
    if masks is None or masks.loadAll():
        return None
    return lambda path: masks.isPathLoaded(path, False)
