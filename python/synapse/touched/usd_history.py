"""\"Keep the history in the USD": one visible node, there only when the artist asks for it."""
from __future__ import annotations

from pathlib import Path
from typing import Any, List, Tuple

from ..core import undo_record
from ..core.parm_code import parm_code
from . import inline

KEY = "synapse_usd_history"
NAME = "SYNAPSE_HISTORY"
CODE = Path(__file__).with_name("usd_history_node.py")


def spot(hou: Any, path: str = "") -> Any:
    """The node it goes after, or the history node when it is there already. Raises when there is no place for it."""
    from . import layer
    target = layer.outside(inline.place(hou, path))
    if target.userData(KEY) is None:
        inline.refuse_between(target)
    return target


def keep(hou: Any, path: str = "") -> Any:
    """Add the node after everything, or move it back there. One undo step."""
    target = spot(hou, path)
    there = inline.marked(target.parent(), KEY)
    if target in there:
        return target
    with inline.building(hou, "SYNAPSE: keep the history in the USD") as make:
        node = make(target.parent(), "pythonscript", NAME, KEY, python=parm_code(CODE.read_text(encoding="utf-8")))
        node.setComment("Notes on each USD setting what SYNAPSE changed. Bypass or delete it and the file has none.")
        node.setGenericFlag(hou.nodeFlag.DisplayComment, True)
        node.setInput(0, target)
        inline.must_cook(hou, node, target)
        inline.hand_over(target, node)
        for old in there:
            inline.take_out(old)
    return node


def nodes(hou: Any) -> List[Any]:
    return [n for n in hou.node("/").allSubChildren(True, True) if n.userData(KEY) is not None]


def stop(hou: Any) -> List[Tuple[str, str]]:
    """Take the node out again. ``[(path, why)]`` for one that had to stay, and for a node after it to look at."""
    from ..server.deep_hands import is_shut
    left = []
    with undo_record.build("SYNAPSE: no history in the USD", hou.undos):
        for node in nodes(hou):
            if is_shut(node):
                left.append((node.path(), "it is inside a locked asset, so it stays"))
            else:
                left += inline.take_out(node)
    return left
