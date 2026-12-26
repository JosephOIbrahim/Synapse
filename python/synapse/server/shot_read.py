"""The questions about a shot, asked of the open scene. On Houdini's main thread; ``hou`` is passed in.

Nothing here raises for a scene that can't be read: the answer's ``why`` says so. Without ``cook`` nothing cooks.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import replace

from ..shot import made_by, source
from ..shot import check as shot_check
from ..shot.report import STANDS_IN, UNSURE, WILL_BITE, Report
from .shot_marks import compare, free_name, mark  # noqa: F401 -- the other two questions, asked by the same name

logger = logging.getLogger(__name__)
UNREADABLE = "Reading the shot stopped because of a problem."
MOST_NODES = 200                        # lines whose node is looked for


def check(hou, node="", *, stopped=None, cook=False) -> Report:
    """What is wrong with the shot that the render node ``node`` gets, and what wasn't read."""
    began, told = time.perf_counter(), {"node": node}
    try:
        found = source.find(hou, node)
        told = dict(node=found.node, source=found.source, frame=found.frame)
        if found.choose or found.why or found.would_cook and not cook:
            return Report(choose=found.choose, why=found.why, would_cook=found.would_cook, **told)
        stage, why = source.stage(hou, found, stopped=stopped)
        if stage is None:
            return Report(why=why, stopped=why == source.STOPPED, seconds=time.perf_counter() - began, **told)
        report = shot_check.read(stage, frame=found.frame, camera=found.camera, settings=found.settings,
                                 stopped=stopped, there=lambda name: _in_scene(hou, name),
                                 find=lambda name: _on_path(hou, name))
        del stage                       # looking for the nodes moves Houdini's own
        report = _with_nodes(hou, found, report, stopped)
        return replace(report, seconds=time.perf_counter() - began, **told)
    except Exception:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the shot could not be read", exc_info=True)
        return Report(why=UNREADABLE, seconds=time.perf_counter() - began, **told)


def _with_nodes(hou, found, report, stopped) -> Report:
    if report.stopped or not report.lines:
        return report
    order = {WILL_BITE: 0, UNSURE: 1, STANDS_IN: 2}
    wanted = [line.path for line in sorted(report.lines, key=lambda x: order[x.group])[:MOST_NODES]]
    made = made_by.nodes(hou, found.source, found.output, wanted, stopped)
    return replace(report, lines=tuple(replace(line, node=made.get(line.path, "")) for line in report.lines))


def _in_scene(hou, name):
    """Whether an ``op:`` name stands for a node of this scene."""
    path = re.match(r"op:([\w/.\-]+)", name)
    if not path:
        return False
    # What a SOP brings in is named after its node, with .sop or .sop.volumes behind it.
    return any(hou.node(p) is not None for p in (path.group(1), re.sub(r"\.sop(\.volumes)?$", "", path.group(1))))


def _on_path(hou, name):
    """Whether Houdini finds a file of this name on its search path."""
    try:
        return bool(hou.findFile(name))
    except hou.OperationFailed:             # its way of saying no
        return False
