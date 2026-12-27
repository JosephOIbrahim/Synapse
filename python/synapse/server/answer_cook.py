"""Cook what one question needs, so "how many points" gets a number.

Reading geometry never cooks (R-019), which is right for looking around and wrong when the artist
asks for a count: the reply was "it hasn't cooked yet" and no way on. ``ready`` cooks the one node
asked about, node by node from the top so the clock is read in between, and only when nothing above
it can run away: a simulation, code that never ran, a loop
and an ONNX node set so that it crashes Houdini never start from here. Then the answer is the one thing the artist can do to get the number.

No time limit can stop a node in the middle of its cook (server/deadline.py), so what may take long
is left out before it starts, and Esc works while it runs.
"""
from __future__ import annotations

import logging
import os
import re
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
#: LOPs that load a file: opening one can bring in a whole set.
_LOADS = {"assetreference", "reference", "sublayer", "loadlayer", "stagemanager", "volume", "valueclip", "filecache",
          "geometrysequence", "geoclipsequence", "assignprototypes", "simulationproxy"}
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


def _solver_in(node: Any, budget: List[int], named: List[Any], unknown: List[str]) -> bool:
    """``named`` collects the nodes outside ``node`` that an Object Merge or its like inside it brings in, and
    ``unknown`` the paths in there that lead to no one node before a cook: worked out in it, or a pattern."""
    from ..dive import walk
    own = node.path().rstrip("/") + "/"
    if walk.simulation(node) or "solver" in walk.type_name(node):   # its inside may not have loaded yet
        return True
    todo = [node]
    while todo:
        here = todo.pop()
        for child in walk.children(here):
            budget[0] -= 1
            if budget[0] < 0 or walk.simulation(child) or walk.category(child) == "Dop":
                return True         # too much to look through counts as one
            stop = _ends_houdini(child)
            if stop is not None:
                raise stop
            links, missing = walk.imports(child)
            named += [link.node for link in links if not link.node.path().startswith(own)]
            unknown += _open(missing)
            todo.append(child)
    return False


def _open(missing: List[str]) -> List[str]:
    """Those of the texts that can lead to a node once it cooks: worked out in it, a pattern, a group or a bundle.
    A plain path to a node that isn't there brings nothing in."""
    return [text for text in missing if re.search(r"[`*?\[\]{}^@%]", text)]


def _hidden_link(node: Any, hou: Any) -> bool:
    """Whether a setting that somebody changed looks up a node by a path that only its cook knows. A node also comes
    with expressions of its own, as a Camera LOP does for its Look At (22.0.508); left as they came they lead nowhere new."""
    from ..dive import walk
    own = [str(walk.ask(p, "name", "")) for p in walk.ask(node, "parms", ()) or () if walk.untouched(p) or _names_shaders(node, p)]
    blind: list = []
    walk.links(node, hou, blind=blind, skip=own)
    return bool(blind)


def _names_shaders(node: Any, parm: Any) -> bool:
    """Whether it names nodes by a plain pattern, as a new Material Library does ("*"), in a network that holds
    only shader nodes. Whichever of them it means, none can run away."""
    from ..dive import walk
    text = walk.ask(parm, "unexpandedString")
    if not isinstance(text, str) or not re.fullmatch(r"[\w*?\[\]\-^ ./]*[*?\[][\w*?\[\]\-^ ./]*", text):
        return False
    for each in text.split():
        where = re.match(r"\^?((?:[^*?\[]*/)?)", each).group(1)
        net = walk.ask(node, "node", None, where if where == "/" else where.rstrip("/")) if where else node
        if net is None or walk.ask(walk.ask(net, "childTypeCategory"), "name") != "Vop":
            return False
    return True


def _ends_houdini(node: Any) -> Optional[_Stop]:
    """Two settings of an ONNX node that Houdini 22.0.508 doesn't survive: with an output of size 0 its cook ends the
    process with a division by zero, with batches of 0 it never comes back. No time limit and no except clause helps."""
    from ..dive import walk
    if walk.type_name(node) != "onnx" or walk.bypassed(node):
        return None
    limited = node.parm("domaxbatch")
    for parm in walk.ask(node, "parms", ()) or ():
        name = str(walk.ask(parm, "name", ""))
        if re.fullmatch(r"output_data\d+", name):
            value = _typed(parm, "evalAsString")
            wrong = value is None or re.search(r":\s*0+(?!\d)", value)
            cure = "a size above 0"
        elif name == "maxbatch":
            value = _typed(parm, "eval")
            wrong = _typed(limited, "eval") != 0 and (value is None or value < 1)
            cure = "1 or more"
        else:
            continue
        if wrong:
            is_ = "is worked out while Houdini cooks, or changes with the frame" if value is None else "is %s" % value
            return _Stop("%s on %s %s, and Houdini can crash or hang when an ONNX node cooks with a 0 there" % (name, node.path(), is_),
                         "give %s on %s %s, then ask again" % (name, node.path(), cure))
    return None


def _typed(parm: Any, read: str) -> Any:
    """What somebody typed there. None for a key, an expression or a variable: at another frame it can be another."""
    from ..dive import walk
    text = walk.ask(parm, "unexpandedString", "")
    if walk.ask(parm, "keyframes") or isinstance(text, str) and re.search(r"[$`]", text):
        return None
    return walk.ask(parm, read)


def _one_ends_houdini(hou: Any) -> Optional[_Stop]:
    """Such a node anywhere in the scene, for a path that isn't known before the cook."""
    from ..dive import walk
    todo, left = [hou.node("/")], MOST_INSIDE
    while todo:
        for child in walk.children(todo.pop(), hou):
            left -= 1
            if left < 0:
                return _Stop("a path inside it is only known once it runs, and the scene is too big to look through first", "")
            stop = _ends_houdini(child)
            if stop is not None:
                return stop
            todo.append(child)
    return None


def _can_run_away(node: Any) -> bool:
    """What :func:`_plan` would not start if it met it."""
    from ..dive import walk
    kind = walk.type_name(node)
    if walk.simulation(node) or "solver" in kind or walk.category(node) in ("Dop", "Top") or _ends_houdini(node):
        return True
    return bool(kind in _CODE or kind in ("file", "alembic") or walk.block_kind(node) or _reads_usd(node)) and not _held(node)


def _calm(hou: Any) -> bool:
    """Nothing in the whole scene could run away, so it doesn't matter what an expression looks up."""
    from ..dive import walk
    todo, left = [hou.node("/")], MOST_INSIDE
    while todo:
        for child in walk.children(todo.pop(), hou):
            left -= 1
            if left < 0 or _can_run_away(child):
                return False
            todo.append(child)
    return True


def _plan(asked: Any, hou: Any, kinds=("Sop",)) -> List[Any]:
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
        if path in done or _held(node):
            continue
        done.add(path)
        if len(done) > MOST_NODES:
            raise _Stop("more than %d nodes above it have not cooked" % MOST_NODES, _show(asked))
        if _from_disk(node):
            todo.append((node, True))
            continue
        if walk.category(node) == "Lop" and _reads_usd(node) and not _fits(node, SECONDS):
            raise _Stop("%s loads a file that has not been read yet, and how long that takes isn't known" % path, _show(asked))
        stop = _ends_houdini(node)
        if stop is not None:
            raise stop
        named: list = []
        unknown: list = []
        if _solver_in(node, inside, named, unknown):
            raise _Stop("it needs the simulation in %s, which SYNAPSE doesn't start" % path,
                        "play the timeline from the first frame to this one, then ask again")
        unknown += _open(walk.imports(node)[1])
        stop = _one_ends_houdini(hou) if unknown else None
        if stop is not None:
            raise _Stop(stop.why, stop.step or _show(asked))
        if walk.category(node) not in kinds + ("Object",):
            raise _Stop("it needs %s, which has not cooked" % path, _show(asked))
        if (walk.type_name(node) in _CODE or walk.block_kind(node)) and not _fits(node, SECONDS):
            what = "code" if walk.type_name(node) in _CODE else "a loop"
            raise _Stop("%s is %s that has not run yet, and how long it takes isn't known" % (path, what), _show(asked))
        todo.append((node, True))
        blind: list = []
        links = walk.links(node, blind=blind)
        if blind and not _fits(node, SECONDS) and _hidden_link(node, hou) and not _calm(hou):
            raise _Stop("what %s reads is only known once it runs" % path, _show(asked))
        above = _wired(node)
        # An Object Merge can name an object: what it shows is read then.
        above += [link.node if link.via == walk.REFERENCE else shown_inside(link.node) for link in links]
        above += [shown_inside(each) for each in named]
        todo += [(n, False) for n in above if walk.category(n) in ("Sop", "Lop", "Dop", "Top", "Chop", "Cop2", "Cop")]
    return order


def _held(node: Any) -> bool:
    from ..dive import walk
    return walk.cooked(node) or walk.held_below(node)


def _reads_usd(node: Any) -> bool:
    """A Reference, a Sublayer or one of their kin, with a file in it."""
    from ..dive import walk
    return walk.type_name(node) in _LOADS and not walk.bypassed(node) and any(
        re.fullmatch(r"(?:file(?:path)?|reffilepath|clipfile|loadclipfilepath)\d*", str(walk.ask(p, "name", "")))
        and walk.ask(p, "unexpandedString", "") for p in walk.ask(node, "parms", ()) or ())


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


def ready(node: Any, hou: Any, seconds: float = SECONDS, clock=time.perf_counter, kinds=("Sop",)) -> Optional[Dict[str, Any]]:
    """Cook ``node`` when that is safe and it is one of ``kinds``. None when there was nothing to do; ``{"cooked_for_answer":
    True, "seconds": ...}`` when it has cooked; else ``{"not_cooked": why, "next_step": ...}``.
    On Houdini's main thread."""
    from ..dive import walk
    from .long_operation import OperationCancelled, long_operation
    if walk.category(node) not in kinds or _held(node):
        return None
    begun = clock()
    try:
        mode = hou.updateModeSetting()
        if mode != hou.updateMode.AutoUpdate:
            raise _Stop("Houdini is set to %s, so nothing cooks by itself" % (
                "Manual" if mode == hou.updateMode.Manual else "On Mouse Up"),
                "set the update menu at the bottom right of Houdini to Auto Update, then ask again")
        order = _plan(node, hou, kinds)
        with long_operation("SYNAPSE: cooking %s for the answer" % node.path()) as op:
            for at, each in enumerate(order):
                left = seconds - (clock() - begun)
                if left <= 0:
                    raise _Stop("it takes longer than %g seconds" % seconds, _show(node))
                if _held(each):
                    continue
                if walk.ask(each, "cookCount", 0) and (walk.ask(each, "lastCookTime", 0) or 0) / 1000.0 > left:
                    raise _Stop("%s took %.0f seconds the last time" % (each.path(), each.lastCookTime() / 1000.0), _show(node))
                if sum(_points(f.node) for f in walk.inputs(each) if f.node is not None and walk.cooked(f.node)) > MOST_POINTS:
                    raise _Stop("%s gets more than %d million points" % (each.path(), MOST_POINTS // 1_000_000), _show(node))
                op.step(at / len(order), each.path())
                each.cook(force=False)
        if not _held(node) and not (walk.category(node) == "Lop" and walk.ask(node, "stage")):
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
