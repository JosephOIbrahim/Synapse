"""Nodes SYNAPSE puts into a LOP chain at the artist's word, and takes out again. Main thread only."""
from __future__ import annotations

import contextlib
import logging
from typing import Any, List, Tuple

from ..core import undo_record
from ..core.errors import SynapseUserError
from ..server.deep_hands import is_shut
from ..server.node_placement import place_nodes
from . import capture

_log = logging.getLogger(__name__)


def place(hou: Any, path: str = "") -> Any:
    """The LOP to add a node after: the one selected, or else what /stage shows. An export node stands for its input."""
    picked = [hou.node(path)] if path else hou.selectedNodes()
    if picked == [None]:
        raise SynapseUserError("%s is gone, so I changed nothing." % path)
    stage = hou.node("/stage")
    node = picked[0] if len(picked) == 1 and is_lop(picked[0]) else stage.displayNode() if stage is not None else None
    if node is not None and not hasattr(node, "setDisplayFlag"):      # an export node
        node = node.input(0)
    if node is None:
        raise SynapseUserError("I found no place for it. Select the last LOP of the shot and send this again.")
    if is_shut(node):
        raise SynapseUserError("%s is inside a locked asset, so I can't add a node there. Select a LOP outside it." % node.path())
    return node


def wants(node: Any) -> bool:
    """It works on whatever the node above it changed, as a new Transform does. So another node above it, though it
    changes nothing itself, may leave it with nothing to work on."""
    make = node.parm("createprims")
    if make is not None and make.evalAsString() == "on":        # it makes its own prim, and the pattern is unused
        return False
    for parm in node.parms():
        try:
            if "lopinputprims" in parm.unexpandedString():
                return True
        except Exception:  # noqa: BLE001 -- a number, so it names no prims
            _log.debug("inline: %s isn't text", parm.name())
    return False


def below(node: Any) -> List[Any]:
    """Who reads ``node``, looking through dots."""
    out, waiting = [], [node]
    while waiting:
        for wire in waiting.pop().outputConnections():
            item = wire.outputItem()
            (waiting if hasattr(item, "isPinned") else out).append(item)
    return out


def refuse_between(node: Any) -> None:
    for reader in below(node):
        if wants(reader):
            raise SynapseUserError("%s works on whatever %s changed, so a node between them could change your picture. Select a "
                                   "later node and send this again." % (reader.path(), node.path()))


def is_lop(node: Any) -> bool:
    return node.type().category().name() == "Lop"


def marked(network: Any, key: str) -> List[Any]:
    return [n for n in network.children() if n.userData(key) is not None]


@contextlib.contextmanager
def building(hou: Any, label: str):
    """One undo step around new nodes. What was made is taken away again when a part of it fails."""
    new: List[Any] = []

    def make(network, kind, name, key, **values):
        node = network.createNode(kind, name)
        new.append(node)
        for setting, value in values.items():
            node.parm(setting).set(value)
        node.setUserData(key, "1")
        return node
    with undo_record.build(label, hou.undos):
        try:
            yield make
        except Exception:
            for node in reversed(new):
                node.destroy()
            raise
        place_nodes(new)
        for node in new:
            capture.made(node, "synapse_layer", hou)


def manual(hou: Any) -> bool:
    return hou.updateModeSetting() == hou.updateMode.Manual


def must_cook(hou: Any, node: Any, above: Any) -> None:
    """Before anything reads the new ``node``: one that doesn't cook would leave the artist without a stage. In Manual
    mode nothing cooks unasked, so there it stays unchecked."""
    if manual(hou):
        return
    try:
        node.cook()
    except hou.Error:
        _log.debug("inline: %s doesn't cook", node.path(), exc_info=True)
    errors = node.errors()
    if not errors and node.stage() is not None:
        return
    if above.errors():
        raise SynapseUserError("%s doesn't cook, so I added nothing after it. Repair that first and send this again." % above.path())
    raise SynapseUserError("Houdini couldn't cook the new node, so I took it out again. Your stage is as it was. Houdini says: %s"
                           % " ".join(" ".join(errors).split())[:200])


def hand_over(old: Any, new: Any, but: tuple = ()) -> None:
    """What read ``old`` reads ``new`` from now on, and the picture shows it if it showed ``old``."""
    for wire in list(old.outputConnections()):
        item = wire.outputItem()
        if wire.outputIndex() or any(item == n for n in (new, *but)):
            continue
        if hasattr(item, "isPinned"):           # a dot
            item.setInput(new)
        else:
            item.setInput(wire.inputIndex(), new)
    if old.isDisplayFlagSet():
        new.setDisplayFlag(True)


def take_out(node: Any) -> List[Tuple[str, str]]:
    """Take it out again. ``[(path, why)]`` for a node after it to look at."""
    check = [(n.path(), "it works on whatever the node above it changed, and %s above it is gone now" % node.name())
             for n in below(node) if wants(n)]
    above = node.input(0)
    if above is not None:
        hand_over(node, above)
    node.destroy()
    return check
