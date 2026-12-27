"""Says when an MPM solver is about to come out wrong because Houdini runs it on the processor.

Measured in Houdini 22.0.508 with nothing else changed: on the processor the solver's own
Kernel Options are -cl-opt-disable, and with that no MPM grain moves along Z, whatever the
material. With no option at all the processor gives what a graphics card gives. The setups of
``h22_recipes`` are made that way, so this is about solvers that somebody else made.

It speaks only after reading the device and the option from Houdini, and changes nothing.
Runs on Houdini's main thread.
"""
from __future__ import annotations

import logging
from typing import Any, List, Optional

from .cache_job import split_type_name

logger = logging.getLogger(__name__)

_PROCESSOR, _GRAPHICS_CARD = 2, 4       # OpenCL's own numbers for CL_DEVICE_TYPE
_AT_FAULT = "-cl-opt-disable"
_MOST_NODES = 500


def on_processor(hou: Any) -> Optional[bool]:
    """Whether this Houdini runs OpenCL on the processor. None when that could not be read."""
    try:
        kind = int(float(hou.hscriptExpression('ocldeviceinfo("CL_DEVICE_TYPE")')))
    except Exception:  # noqa: BLE001 -- unread is an answer of its own: say nothing
        logger.debug("OpenCL device not read", exc_info=True)
        return None
    return {_PROCESSOR: True, _GRAPHICS_CARD: False}.get(kind)


def is_mpm_solver(node: Any) -> bool:
    namespace, base, _version = split_type_name(node.type().name())
    return not namespace and base == "mpmsolver"


def _stands_still(node: Any) -> bool:
    """Whether this is an MPM solver whose grains don't move along Z on the processor."""
    if not is_mpm_solver(node):
        return False
    parm = node.parm("kerneloptions")
    return parm is not None and _AT_FAULT in str(parm.evalAsString())


def _loads_files(node: Any) -> bool:
    if split_type_name(node.type().name())[1] not in ("filecache", "vellumio"):
        return False
    parm = node.parm("loadfromdisk")
    return bool(parm is not None and parm.eval())


def solver_above(node: Any) -> Optional[Any]:
    """The first MPM solver with the option at fault that simulates into ``node`` along its wires.

    Bypassed solvers and caches that load files don't count. A solver reached only through
    a path in a parameter, such as an Object Merge, is not found.
    """
    todo: List[Any] = [n for n in node.inputs() if n is not None]
    seen = set()
    while todo and len(seen) < _MOST_NODES:
        here = todo.pop(0)
        if here.path() in seen:
            continue
        seen.add(here.path())
        bypassed = getattr(here, "isBypassed", lambda: False)()
        if not bypassed and _stands_still(here):
            return here
        if bypassed or not _loads_files(here):
            todo.extend(n for n in here.inputs() if n is not None)
    return None


def words(solver: Any) -> str:
    """What to tell the artist about this solver once the device is known to be the processor."""
    return ("This Houdini simulates %s on the processor, with Kernel Options at %s. That way sand and other "
            "MPM materials don't move along Z, so a pile spreads along X only (measured in Houdini 22.0.508). "
            "To repair it, clear Kernel Options, under Advanced and OpenCL. SYNAPSE has not "
            "changed it." % (solver.path(), _AT_FAULT))


def note_above(node: Any, hou: Any) -> str:
    """:func:`words` when such a solver feeds ``node`` and the processor runs it, else nothing."""
    try:
        solver = solver_above(node)
        return words(solver) if solver is not None and on_processor(hou) else ""
    except Exception:  # noqa: BLE001 -- a note must never stop the cache it is about
        logger.debug("MPM device note skipped", exc_info=True)
        return ""


def note_for(nodes: Any, hou: Any) -> str:
    """:func:`words` when one of these nodes is such a solver and the processor runs it."""
    try:
        solver = next((n for n in nodes if _stands_still(n)), None)
        return words(solver) if solver is not None and on_processor(hou) else ""
    except Exception:  # noqa: BLE001 -- a note must never fail the build it is about
        logger.debug("MPM device note skipped", exc_info=True)
        return ""
