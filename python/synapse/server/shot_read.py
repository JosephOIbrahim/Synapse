"""The two questions about a shot, asked of the open scene. On Houdini's main thread; ``hou`` is passed in.

Nothing here raises for a scene that can't be read: the answer's ``why`` says so. Without ``cook`` nothing cooks.
"""
from __future__ import annotations

import logging
import time

from ..shot import source
from ..shot.report import Report

logger = logging.getLogger(__name__)
UNREADABLE = "Reading the shot stopped because of a problem."


def check(hou, node="", *, stopped=None, cook=False) -> Report:
    """What is wrong with the shot that the render node ``node`` gets, and what wasn't read."""
    began = time.perf_counter()
    try:
        found = source.find(hou, node)
    except Exception:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the render node could not be found", exc_info=True)
        return Report(node=node, why=UNREADABLE)
    told = dict(node=found.node, source=found.source, frame=found.frame)
    if found.choose or found.why or found.would_cook and not cook:
        return Report(choose=found.choose, why=found.why, would_cook=found.would_cook, **told)
    return Report(why="not built yet", seconds=time.perf_counter() - began, **told)
