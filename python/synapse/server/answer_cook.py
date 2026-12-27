"""Cook what one question needs, so "how many points" gets a number.

Reading geometry never cooks (R-019), which is right for looking around and wrong when the artist
asks for a count: the reply was "it hasn't cooked yet" and no way on. ``ready`` cooks the one node
asked about, node by node from the top so the clock is read in between, and only when nothing above
it can run away: a simulation, code that never ran, and a loop never start from here. Then the
answer is the one thing the artist can do to get the number.

No time limit can stop a node in the middle of its cook (server/deadline.py), so what may take long
is left out before it starts, and Esc works while it runs.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

_log = logging.getLogger(__name__)

#: For all of it, on Houdini's main thread.
SECONDS = 4.0
#: Nodes that may have to be worked out, and nodes opened inside assets to look for a solver.
MOST_NODES, MOST_INSIDE = 300, 3000
#: Points coming in from which the next node is not started.
MOST_POINTS = 2_000_000
#: A file bigger than this is not loaded for an answer.
MOST_BYTES = 500_000_000
_CODE = {"python", "pythonscript", "pythonsnippet"}
#: How ``not_cooked`` begins when the cook ran and Houdini gave an error.
FAILED = "it has an error"


class _Stop(Exception):
    """``why`` it isn't cooked, and what the artist can do."""

    def __init__(self, why: str, step: str):
        super().__init__(why)
        self.why, self.step = why, step


def shown_inside(node: Any) -> Any:
    """The SOP that an object shows, or the node itself."""
    from ..dive import walk
    if walk.category(node) != "Object":
        return node
    inner = walk.ask(node, "displayNode")
    return inner if inner is not None and walk.category(inner) == "Sop" else node


def _show(node: Any) -> str:
    return "turn on the display flag of %s, let it cook, then ask again" % node.path()


def _fits(node: Any, left: float) -> bool:
    """It cooked before, and the last time took less than what is left."""
    from ..dive import walk
    took = walk.ask(node, "lastCookTime")
    return bool(walk.ask(node, "cookCount", 0)) and isinstance(took, (int, float)) and took / 1000.0 <= left


def _solver_in(node: Any, budget: List[int]) -> bool:
    from ..dive import walk
    if walk.simulation(node):
        return True
    todo = [node]
    while todo:
        here = todo.pop()
        for child in walk.children(here):
            budget[0] -= 1
            if budget[0] < 0 or walk.simulation(child) or walk.category(child) == "Dop":
                return True         # too much to look through counts as one
            todo.append(child)
    return False


def _plan(asked: Any) -> List[Any]:
    """The nodes to work out, sources first. Raises :class:`_Stop` for what must not start."""
    from ..dive import walk
    order, done, inside = [], set(), [MOST_INSIDE]
    todo = [(asked, False)]
    while todo:
        node, ready_ = todo.pop()
        path = node.path()
        if ready_:
            order.append(node)
            continue
        if path in done or walk.cooked(node):
            continue
        done.add(path)
        if len(done) > MOST_NODES:
            raise _Stop("more than %d nodes above it have not cooked" % MOST_NODES, _show(asked))
        if _from_disk(node):
            todo.append((node, True))
            continue
        if _solver_in(node, inside):
            raise _Stop("it needs the simulation in %s, which SYNAPSE doesn't start" % path,
                        "play the timeline from the first frame to this one, then ask again")
        if walk.category(node) not in ("Sop", "Object"):
            raise _Stop("it needs %s, which has not cooked" % path, _show(asked))
        if (walk.type_name(node) in _CODE or walk.block_kind(node)) and not _fits(node, SECONDS):
            what = "code" if walk.type_name(node) in _CODE else "a loop"
            raise _Stop("%s is %s that has not run yet, and how long it takes isn't known" % (path, what), _show(asked))
        todo.append((node, True))
        blind: list = []
        links = walk.links(node, blind=blind)
        if blind and not _fits(node, SECONDS):
            raise _Stop("what %s reads is only known once it runs" % path, _show(asked))
        above = _wired(node)
        # An Object Merge can name an object: what it shows is read then.
        above += [link.node if link.via == walk.REFERENCE else shown_inside(link.node) for link in links]
        todo += [(n, False) for n in above if walk.category(n) in ("Sop", "Lop", "Dop", "Top", "Chop", "Cop2", "Cop")]
    return order


def _wired(node: Any) -> List[Any]:
    """The nodes whose result it takes in: of a Switch, the one that is picked."""
    from ..dive import walk
    picked = walk.chosen_input(node)
    return [f.node for f in walk.inputs(node)
            if f.node is not None and (picked is None or picked.index in (None, f.index))]


def _from_disk(node: Any) -> bool:
    """Whether it plays a file in place of what comes in, so nothing above it cooks."""
    from ..dive import walk
    if walk.bypassed(node):
        return False
    held = walk.disk(node)
    if walk.type_name(node) == "file" and walk.inputs(node) and held.on is not True \
            and walk.token(node.parm("filemode")) != "none":
        raise _Stop("%s writes a file when it cooks" % node.path(), _show(node))
    if held.on is True or walk.type_name(node) in ("file", "alembic"):
        file = held.file or str(walk.ask(node.parm("fileName"), "evalAsString", "") or "")
        try:
            size = os.path.getsize(file) if file else 0
        except OSError:             # not a file on disk: the cook says what is wrong with it
            size = 0
        if size > MOST_BYTES:
            raise _Stop("%s loads a file of %.1f GB" % (node.path(), size / 1e9), _show(node))
    return held.on is True


def _points(node: Any) -> int:
    from ..dive import walk
    from .introspection import _intrinsic_count
    return _intrinsic_count(walk.ask(node, "geometry"), "pointcount") or 0


def ready(node: Any, hou: Any, seconds: float = SECONDS, clock=time.perf_counter) -> Optional[Dict[str, Any]]:
    """Cook ``node`` when that is safe. None when there was nothing to do; ``{"cooked_for_answer":
    True, "seconds": ...}`` when it has cooked; else ``{"not_cooked": why, "next_step": ...}``.
    On Houdini's main thread."""
    from ..dive import walk
    from .long_operation import OperationCancelled, long_operation
    if walk.category(node) != "Sop" or walk.cooked(node):
        return None
    begun = clock()
    try:
        mode = hou.updateModeSetting()
        if mode != hou.updateMode.AutoUpdate:
            raise _Stop("Houdini is set to %s, so nothing cooks by itself" % (
                "Manual" if mode == hou.updateMode.Manual else "On Mouse Up"),
                "set the update menu at the bottom right of Houdini to Auto Update, then ask again")
        order = _plan(node)
        with long_operation("SYNAPSE: cooking %s for the answer" % node.path()) as op:
            for at, each in enumerate(order):
                left = seconds - (clock() - begun)
                if left <= 0:
                    raise _Stop("it takes longer than %g seconds" % seconds, _show(node))
                if walk.cooked(each):
                    continue
                if walk.ask(each, "cookCount", 0) and (walk.ask(each, "lastCookTime", 0) or 0) / 1000.0 > left:
                    raise _Stop("%s took %.0f seconds the last time" % (each.path(), each.lastCookTime() / 1000.0), _show(node))
                if sum(_points(f.node) for f in walk.inputs(each) if f.node is not None and walk.cooked(f.node)) > MOST_POINTS:
                    raise _Stop("%s gets more than %d million points" % (each.path(), MOST_POINTS // 1_000_000), _show(node))
                op.step(at / len(order), each.path())
                each.cook(force=False)
        if not walk.cooked(node):
            raise _Stop(walk.failure(node) or "Houdini still calls it not cooked", _show(node))
        return {"cooked_for_answer": True, "seconds": round(clock() - begun, 2)}
    except _Stop as stop:
        return {"not_cooked": stop.why, "next_step": "To get the number: %s." % stop.step}
    except OperationCancelled:
        return {"not_cooked": "it was stopped with Esc", "next_step": "To get the number: %s." % _show(node)}
    except hou.Error as exc:            # the rest of the node is still read
        if type(exc).__name__ == "OperationInterrupted":
            return {"not_cooked": "it was stopped with Esc", "next_step": "To get the number: %s." % _show(node)}
        said = walk.failure(node) or " ".join(str(exc).split())[:200]
        return {"not_cooked": "%s: %s" % (FAILED, said), "next_step": "Fix that error, then ask again."}
