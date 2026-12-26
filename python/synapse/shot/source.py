"""Which node renders the shot, which node feeds it, and at which frame. The only file here that asks Houdini.

A render node has no stage of its own (measured, 22.0.508): what renders is the stage of the node that feeds it.
``find`` cooks nothing. ``stage`` asks that node for its stage, so it cooks when ``found.would_cook`` names it.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, List, Optional, Tuple

from ..dive import walk

logger = logging.getLogger(__name__)

# Render nodes by (kind of node, type). The karma LOP brings render settings of its own, so its own stage renders.
# The Karma node in /out renders objects from /obj and names no LOP.
FED, ITSELF, NAMED = "fed", "itself", "named"
RENDERS = {("Lop", "usdrender_rop"): FED, ("Lop", "karma"): ITSELF, ("Driver", "usdrender"): NAMED}
STOPPED = "it was stopped"
PIECE = .25                             # seconds of loading payloads between two looks at whether Esc was pressed


@dataclass(frozen=True)
class Source:
    node: str = ""                      # the render node
    source: str = ""                    # the node whose stage renders
    frame: float = 0.0
    choose: Tuple[str, ...] = ()        # several render nodes: which one?
    would_cook: Tuple[str, ...] = ()
    why: str = ""
    output: int = 0                     # of ``source``
    camera: str = ""                    # what the render node itself says over the stage, "" when nothing
    settings: str = ""


def find(hou: Any, node: str = "") -> Source:
    """The render node ``node``, else the one there is, else the one that is selected. Reads, and cooks nothing."""
    render, choose, why = _pick(hou, node)
    if render is None:
        return Source(node=node, choose=choose, why=why)
    path, frame = render.path(), _frame(hou, render)
    said = {name: str(_value(render, parm) or "").strip() for name, parm in
            (("camera", "override_camera"), ("settings", "rendersettings"))}
    fed, output, why = _feeds(hou, render)
    if fed is None:
        return Source(path, frame=frame, why=why, **said)
    waits = () if _held(hou, fed, frame) else (fed.path(),)
    return Source(path, fed.path(), frame, (), waits, "", output, **said)


def stage(hou: Any, found: Source, stopped: Optional[Callable[[], bool]] = None) -> Tuple[Any, str]:
    """``(a stage of our own with every payload loaded, "")`` or ``(None, why)``. Houdini's own stage, and what the
    viewport leaves out, stay as they are. It is good until another node is asked for its stage.
    With ``stopped``, payloads come in a few at a time, and a yes from it gives ``(None, STOPPED)``."""
    from pxr import Usd

    node = walk.ask(hou, "node", None, found.source) if found.source else None
    if node is None:
        return None, found.why or "The node that feeds the render isn't there any more."
    asked = {"output_index": found.output} if found.output else {}
    if found.frame != hou.frame():
        asked["frame"] = found.frame
    theirs, error, said = None, None, ""
    try:
        theirs = node.stage(**asked)
        said = " ".join(" ".join(node.errors()).split())        # it was just asked to cook, so this cooks no more
    except Exception as exc:  # noqa: BLE001 -- hou raises many kinds; each is put into words below
        logger.debug("shot: no stage from %s", found.source, exc_info=True)
        error = exc
    if type(error).__name__ == "OperationInterrupted" or "interrupted" in said.lower():
        return None, STOPPED
    if said or error is not None:
        return None, "%s has an error: %s" % (found.source, (said or str(error) or type(error).__name__)[:200])
    if not theirs:
        return None, "%s gives no stage, and Houdini names no error on it." % found.source
    ours = Usd.Stage.Open(theirs.GetRootLayer(), theirs.GetSessionLayer(), theirs.GetPathResolverContext(),
                          Usd.Stage.LoadAll if stopped is None else Usd.Stage.LoadNone)
    muted = list(theirs.GetMutedLayers())
    if muted:
        ours.MuteAndUnmuteLayers(muted, [])
    if stopped is not None and not _load(ours, stopped):
        return None, STOPPED
    return ours, ""


def _load(ours, stopped) -> bool:
    """Every payload, in pieces, with those that turn up inside the ones loaded. False when it was stopped."""
    from pxr import Usd

    asked, size = set(), 32
    while True:
        if stopped():
            return False
        waiting = [path for path in ours.FindLoadable() if path not in asked]
        if not waiting:
            break
        start = 0
        while start < len(waiting):
            if start and stopped():
                return False
            some = waiting[start:start + size]
            start += len(some)
            asked.update(some)
            began = time.perf_counter()
            ours.LoadAndUnload(some, [], Usd.LoadWithoutDescendants)
            # Every piece costs a recompose: large ones while they are quick, small ones when files are slow.
            took = time.perf_counter() - began
            size = size * 2 if took < PIECE else max(1, size // 2) if took > 4 * PIECE else size
    ours.SetLoadRules(Usd.StageLoadRules.LoadAll())      # the same rules LoadAll opens with
    return True


# -- which render node ------------------------------------------------------------------

def kind(node: Any) -> str:
    """How a node renders a Solaris stage, "" when it doesn't."""
    return RENDERS.get((walk.category(node), walk.type_name(node)), "")


def _pick(hou, name) -> Tuple[Any, Tuple[str, ...], str]:
    if name:
        node = walk.ask(hou, "node", None, name)
        if node is None:
            return None, (), "There is no node %s." % name
        if kind(node) or node.parm("loppath") is not None and walk.category(node) == "Driver":
            return node, (), ""
        return None, (), "%s doesn't render a Solaris stage." % name
    there = _render_nodes(hou)
    if len(there) > 1:
        chosen = [n for n in walk.ask(hou, "selectedNodes", ()) or () if any(walk.same(n, r) for r in there)]
        if len(chosen) != 1:
            return None, tuple(sorted(n.path() for n in there)), ""
        there = chosen
    if not there:
        return None, (), "There is no render node for Solaris in this scene."
    return there[0], (), ""


def _render_nodes(hou) -> List[Any]:
    """Every one that is switched on, wherever its network sits. What is inside a locked asset belongs to the asset."""
    everything = walk.ask(hou.root(), "allSubChildren", (), True, False) or ()
    return [n for n in everything if kind(n) and not walk.bypassed(n) and not walk.locked(n)]


def _feeds(hou, render) -> Tuple[Any, int, str]:
    how = kind(render)
    if how == ITSELF:
        return render, 0, ""
    if walk.category(render) == "Lop":
        feeds = [f for f in walk.inputs(render) if f.index == 0]
        if feeds and feeds[0].node is not None:
            return feeds[0].node, feeds[0].output, ""
    named = _value(render, "loppath")
    if named is None:
        return None, 0, "Which node %s renders could not be read without cooking." % render.path()
    if not str(named).strip():
        return None, 0, "Nothing is wired into %s, and it names no other node." % render.path()
    node = walk.ask(render, "node", None, str(named).strip())
    if node is not None and walk.ask(node, "displayNode") is not None and walk.category(node) != "Lop":
        node = node.displayNode()               # a whole network was named
    if node is None or not callable(getattr(node, "stage", None)):
        return None, 0, "%s renders %s, which isn't a Solaris node." % (render.path(), named)
    return node, 0, ""


def _value(node, name) -> Any:
    """A setting as text. "" when the node has no such setting, None when reading it could cook."""
    parm = node.parm(name)
    return "" if parm is None else walk.ask(parm, "evalAsString")


# -- when ---------------------------------------------------------------------------------

def _frame(hou, render) -> float:
    """The frame on screen where the render covers it, else the first one it renders."""
    now = float(hou.frame())
    how = render.parm("trange")
    if how is None or walk.token(how) in ("", "0", "off", "3", "stage"):
        return now
    first, last, step = [walk.ask(p, "eval") for p in render.parmTuple("f") or ()] or (None, None, None)
    if first is None or last is None:
        return now
    step = abs(float(step or 1)) or 1.0
    inside = min(first, last) <= now <= max(first, last)
    on_step = abs((now - first) / step - round((now - first) / step)) < 1e-6
    return now if inside and on_step else float(first)


def _held(hou, node, frame) -> bool:
    """Whether Houdini holds the node's stage for that frame, so asking for it cooks nothing."""
    if not walk.cooked(node) and not walk.held_below(node):
        return False
    return frame == float(hou.frame()) or walk.time_dependent(node) is False
