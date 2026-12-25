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
WALK_NODES = 200           # upstream of the display node, asked for errors and warnings
WALK_SECONDS = .25         # checked between nodes only: one slow node can overrun it
SLOW = "reading this scene held up Houdini twice, so SYNAPSE stops reading it for this session"
MANUAL = "Houdini is set to manual update"
UNREADABLE = "it could not be read"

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


def read(paths=(), scene="", found=None, counted=True) -> "shot.Shot | None":
    """The ``Shot`` around the changed node ``paths``, or None when there is none to read:
    the change was outside Solaris, or nothing is on display there. Without paths, the
    shot in /stage. With ``scene``, None too when that is not the open file. Never raises.

    ``found``, a dict, is filled for ``progress.look``: the network, the node on display,
    the frame, and the errors and warnings from it upward. It is filled only when the read came back in time. ``counted`` off is a read the
    artist asked for: it never counts toward stopping the reads of this session."""
    if not enabled():
        return None
    if not counted:
        if _slow >= SLOW_READS:        # stopped stays stopped, and the one notice is left
            return shot.Shot(why=SLOW)
    elif _slow > SLOW_READS:
        return None
    elif _slow == SLOW_READS:
        _count(True)               # say so once
        return shot.Shot(why=SLOW)
    try:
        import hou

        from ..server.main_thread import run_on_main
        def job():
            # Into a dict of its own: after a timeout this still runs, and the caller's
            # must not be filled behind its back.
            own = None if found is None else {}
            return _read(hou, tuple(paths or ("/stage",)), scene, own, counted), own

        read_, own = run_on_main(job, timeout=WAIT, record_stall=False, label="shot_facts_read")
        if found is not None:
            found.update(own)
        return read_
    except Exception as exc:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the shot could not be read (%s)", type(exc).__name__, exc_info=True)
        # Only a wait given up on is "did not answer". Anything else answered, and failed.
        waited = any(k.__name__ in ("MainThreadTimeout", "TimeoutError") for k in type(exc).__mro__)
        return shot.Shot(why="Houdini was busy or did not answer" if waited else UNREADABLE)


def _count(slow) -> None:
    global _slow
    with _lock:
        _slow += bool(slow)


def _read(hou, paths, scene, found=None, counted=True):
    from ..scene_recipes.reader import scene_path
    if scene and scene_path(hou) != scene:
        return None
    network = next((n for n in (_network(hou, p) for p in paths) if n is not None), None)
    node = network.displayNode() if network is not None else None
    if node is None:
        return None
    if found is not None:
        found.update(network=network.path(), network_id=_ident(network), display=node.path(), ident=_ident(node),
                     frame=hou.frame())
    if hou.updateModeSetting() == hou.updateMode.Manual:
        return shot.Shot(why=MANUAL)
    # Timed here, on the main thread: asking for the stage can cook it, and a caller that
    # stopped waiting must still count the hold.
    began = time.perf_counter()
    try:
        stage, broke = None, False
        try:
            stage = node.stage()
        except Exception as exc:  # noqa: BLE001 -- the errors above are still read
            logger.warning("the stage could not be read (%s)", type(exc).__name__, exc_info=True)
            broke = True
        failed = node.errors()
        if found is not None:
            found.update(upstream(node))
        if failed:
            return shot.Shot(why="%s has an error" % node.path())
        if broke:
            return shot.Shot(why=UNREADABLE)
        if not stage:
            return None
        return shot.read(stage, frame=hou.frame(), loaded=_loaded(network))
    finally:
        if counted:
            _count((time.perf_counter() - began) * 1000.0 > SLOW_MS)


def _ident(node):
    try:
        return node.sessionId()
    except Exception:  # noqa: BLE001 -- not known is an answer
        logger.debug("session id not read", exc_info=True)
        return None


def upstream(node, max_nodes: int = WALK_NODES, seconds: float = WALK_SECONDS) -> dict:
    """``{"error": (path, text), "warnings": ((path, text), ...)}`` from the display
    ``node`` upward, by wires. Main thread only. The error is one with no other found
    above it. ``seconds`` is checked between nodes, so one slow node can overrun it."""
    stop = time.monotonic() + seconds
    seen, order, errors, warnings, above = {node.path()}, [node], {}, [], {}
    for count, at in enumerate(order):          # grows as it is walked
        if count and time.monotonic() > stop:
            break
        try:
            path, told = at.path(), at.errors()
            if told:
                errors[path] = str(told[0])
            warnings += [(path, str(text)) for text in at.warnings()]
            above[path] = []
            for source in at.inputs():
                if source is None:
                    continue
                name = source.path()
                above[path].append(name)
                if name not in seen and len(order) < max_nodes:
                    seen.add(name)
                    order.append(source)
        except Exception:  # noqa: BLE001 -- a node that can't be asked is passed over
            logger.debug("upstream", exc_info=True)

    def over(path):                             # every node above it
        todo, met = list(above.get(path, ())), set()
        while todo:
            name = todo.pop()
            if name not in met:
                met.add(name)
                todo.extend(above.get(name, ()))
        return met

    roots = [path for path in errors if not over(path) & set(errors)]
    error = ()
    if errors:
        path = roots[0] if roots else next(iter(errors))
        error = (path, errors[path])
    return {"error": error, "warnings": tuple(warnings)}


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
