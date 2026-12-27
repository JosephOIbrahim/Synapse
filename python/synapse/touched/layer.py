"""What SYNAPSE adds to a stage on a USD layer of its own, with one switch.

Between two Configure Layer nodes sits what SYNAPSE adds, in the open, in the artist's own network::

    the shot -> synapse_begin -> what SYNAPSE adds -> synapse_end -> SYNAPSE_LAYER (Switch) -> the rest

The switch picks synapse_end, or synapse_begin, which is the shot without it. Bypassing one node in between
leaves out that one change. What SYNAPSE sets on the artist's own nodes stays there: take back is for that.
A null or a render node at the end of the new work stays after the switch: it adds nothing to the stage, and
whatever renders it has to follow the switch.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, List, Optional, Tuple

from ..core import undo_record
from ..core.errors import SynapseUserError
from ..server.deep_hands import is_shut
from . import inline, record

_log = logging.getLogger(__name__)

KEY = "synapse_layer"               # on all three nodes
NAME, BEGIN, END = "SYNAPSE_LAYER", "synapse_begin", "synapse_end"
FILE = "$HIP/usd/${HIPNAME}_synapse.usda"
ENDS = frozenset(("null", "output"))                        # they add nothing to the stage
BREAKS = frozenset(("configurelayer", "layerbreak"))        # they start layers of their own
_ON = "SYNAPSE's work is in the picture. Select Input 0 leaves it out."
_OFF = "SYNAPSE's work is OFF, also in a render from this file. Select Input 1 brings it back."


def sound(hou: Any) -> List[Any]:
    """The switches with their pair as SYNAPSE wired it. A copy without its pair is passed over, unless it is all there is."""
    good, why = [], None
    for switch in switches(hou):
        try:
            ends(switch)
            good.append(switch)
        except SynapseUserError as exc:
            why = exc
    if why is not None and not good:
        raise why
    return good


def switches(hou: Any) -> List[Any]:
    return [n for n in hou.node("/").allSubChildren(True, True) if n.userData(KEY) is not None and _kind(n) == "switch"]


def _kind(node: Any) -> str:
    return node.type().name().split("::")[0]


def ends(switch: Any) -> Tuple[Any, Any]:
    """Its begin and end, or a refusal when somebody rewired it."""
    begin, end = switch.input(0), switch.input(1)
    if begin is None or end is None or any(_kind(n) != "configurelayer" or n.userData(KEY) is None for n in (begin, end)) \
            or begin == end or begin not in chain(end):
        raise SynapseUserError("The wires of %s were changed, so I leave it alone. Its first input has to be %s and its "
                               "second %s, with SYNAPSE's nodes between them." % (switch.path(), BEGIN, END))
    return begin, end


def chain(end: Any) -> List[Any]:
    """The nodes straight above ``end`` on its first input, up to its begin."""
    out, node = [], end.input(0)
    while node is not None and node not in out:
        out.append(node)
        if node.userData(KEY) is not None:
            break
        node = node.input(0)
    return out


def outside(node: Any) -> Any:
    """``node``, or the switch when it is one of the layer's own nodes."""
    for switch in inline.marked(node.parent(), KEY):
        if _kind(switch) == "switch" and switch.input(1) is not None and node in (switch.input(1), *chain(switch.input(1))):
            return switch
    return node


def spot(hou: Any, path: str = "") -> Any:
    """The node it goes after. Raises when there is no place for it."""
    from . import usd_history
    target = inline.place(hou, path)
    if target.userData(usd_history.KEY) is not None and target.input(0) is not None:    # the history goes last
        target = target.input(0)
    there = [n for n in inline.marked(target.parent(), KEY) if _kind(n) == "switch"]
    if there:
        raise SynapseUserError("%s is already there." % there[0].path())
    inline.refuse_between(target)
    return target


def start(hou: Any, path: str = "") -> Any:
    target = spot(hou, path)
    network = target.parent()
    with inline.building(hou, "SYNAPSE: its work on its own layer") as make:
        begin = make(network, "configurelayer", BEGIN, KEY, startnewlayer=1)
        end = make(network, "configurelayer", END, KEY, setsavepath=1, savepath=FILE, startnewlayer=1)
        switch = make(network, "switch", NAME, KEY, input=1)
        _label(hou, switch, True)
        begin.setInput(0, target)
        end.setInput(0, begin)
        switch.setInput(0, begin)
        switch.setInput(1, end)
        inline.must_cook(hou, switch, target)
        inline.hand_over(target, switch, (begin,))
    return switch


def strangers(hou: Any, made: List[str], known: Any) -> List[str]:
    """New nodes beside a switch that no tool reported, so that nobody is left to say they aren't on the layer.
    ``known``: the session ids of the nodes from before the turn."""
    held = {n.path() for s in sound(hou) for n in chain(s.input(1))} | set(made)
    return list(dict.fromkeys(n.path() for s in sound(hou) for n in s.parent().children()
                              if n.sessionId() not in known and n.path() not in held and _adds(n) and n.userData(KEY) is None))


def gather(hou: Any, made: List[str]) -> Tuple[List[str], List[str]]:
    """After a turn: what SYNAPSE made straight after a switch goes into its layer. The order of the chain stays, so
    the picture does. ``(moved in now, new nodes that aren't on the layer though they add to the stage)``."""
    new = [n for n in map(hou.node, made) if n is not None and inline.is_lop(n)]
    moved = []
    for switch in sound(hou):
        mine = [n for n in new if n.parent() == switch.parent()]
        if not mine or is_shut(switch) or not on(switch):
            continue
        _, end = ends(switch)
        last, run = _run(switch, mine)
        if run:
            with undo_record.panel_call(), undo_record.step("SYNAPSE: its work on its own layer", hou.undos) as step, \
                    hou.undos.group(step.label):
                for node in run:
                    inline.hand_over(node, last)
                    node.setInput(0, end.input(0))
                    end.setInput(0, node)
            moved += [n.path() for n in run]
    held = {n.path() for s in sound(hou) for n in chain(s.input(1))}
    return moved, [n.path() for n in new if n.path() not in held and _adds(n) and any(n.parent() == s.parent() for s in sound(hou))]


def _adds(node: Any) -> bool:
    return _kind(node) not in ENDS and hasattr(node, "setDisplayFlag")      # an export node has none


def _run(switch: Any, mine: List[Any]) -> Tuple[Any, List[Any]]:
    """``(the node they hang on, the new nodes one after another below the switch)``. The history node may sit in
    between: it only takes notes, and goes last."""
    from . import usd_history
    last, after = switch, switch.outputs()
    if len(after) == 1 and after[0].userData(usd_history.KEY) is not None and not switch.isDisplayFlagSet():
        last, after = after[0], after[0].outputs()
    top, run = last, []
    while len(after) == 1 and not last.isDisplayFlagSet():
        node = after[0]
        wires = node.inputConnections()
        if node not in mine or not hasattr(node, "setDisplayFlag") or _kind(node) in BREAKS or len(wires) != 1 \
                or wires[0].inputIndex() or wires[0].inputItem() != last or _named(node) \
                or any(map(inline.wants, (node, *inline.below(node)))):
            break
        run.append(node)
        last, after = node, node.outputs()
    while run and not _adds(run[-1]):
        run.pop()
    return top, run


def _named(node: Any) -> bool:
    """A setting somewhere names it by its path, as a render node in /out can. Inside the layer it would show
    SYNAPSE's work there whatever the switch says."""
    for parm in node.parmsReferencingThis():
        try:
            text = parm.unexpandedString()
        except Exception:  # noqa: BLE001 -- a number or an expression, so no path that is typed
            _log.debug("layer: %s isn't text", parm.name())
            continue
        if text and parm.node().node(text) == node:
            return True
    return False


def dark(hou: Any, switch: Any) -> bool:
    """No light is left in what the network shows. False when that can't be told, or would cook in Manual mode."""
    from pxr import Usd, UsdLux
    shown = switch.parent().displayNode()
    stage = None if shown is None or inline.manual(hou) else shown.stage()
    if stage is None:
        return False
    until = time.monotonic() + 1.0
    for i, prim in enumerate(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies())):
        if prim.HasAPI(UsdLux.LightAPI) or i % 1000 == 999 and time.monotonic() > until:
            return False
    return True


def files(hou: Any, scene: Optional[str] = None) -> List[str]:
    """Where a USD export writes the layer. ``scene``: as if the scene file had this path."""
    folder, _, name = (scene or hou.hipFile.path()).replace("\\", "/").rpartition("/")
    names = {"HIP": folder, "HIPNAME": name.rpartition(".")[0] or name}
    return [re.sub(r"\$(?:\{(HIP|HIPNAME)\}|(HIPNAME|HIP)\b)", lambda m: names[m.group(1) or m.group(2)],
                   ends(switch)[1].parm("savepath").unexpandedString()) for switch in switches(hou)]


def on(switch: Any) -> bool:
    return switch.parm("input").eval() == 1 and not switch.isBypassed()  # noqa: S307 -- hou.Parm.eval


def flip(hou: Any, to: bool) -> List[Any]:
    found = sound(hou)
    if not found:
        raise SynapseUserError("SYNAPSE's work isn't on a layer of its own in this scene.")
    for switch in found:
        if is_shut(switch):
            raise SynapseUserError("%s is inside a locked asset, so I can't switch it." % switch.path())
    with undo_record.build("SYNAPSE: its layer %s" % ("on" if to else "off"), hou.undos):
        for switch in found:
            switch.bypass(False)
            switch.parm("input").set(int(to))
            _label(hou, switch, to)
    return found


def _label(hou: Any, switch: Any, to: bool) -> None:
    switch.setComment(_ON if to else _OFF)
    switch.setGenericFlag(hou.nodeFlag.DisplayComment, True)
    switch.setColor(hou.Color((0.35, 0.55, 0.35) if to else (0.85, 0.2, 0.15)))


def off(hou: Any) -> List[str]:
    return [s.path() for s in sound(hou) if not on(s)]


def inside(switch: Any) -> Tuple[List[str], List[str]]:
    """``(made by SYNAPSE as its records say, without such a record)`` between begin and end."""
    ours, others = [], []
    for node in chain(ends(switch)[1])[:-1]:
        (ours if any(c.get("made") for c in record.load(node)["changes"]) else others).append(node.path())
    return ours, others


def elsewhere(hou: Any) -> List[str]:
    """Nodes with SYNAPSE's records that no switch takes out of the picture."""
    held: set = set()
    for switch in sound(hou):
        for node in chain(switch.input(1)):
            if node != switch.input(0):
                held.update(n.path() for n in (node, *node.allSubChildren(True, True)))
    return [n.path() for n in hou.node("/").allSubChildren(True, True)
            if n.userData(record.KEY) is not None and n.path() not in held and n.userData(KEY) is None]

