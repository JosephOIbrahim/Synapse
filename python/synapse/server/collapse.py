"""Put nodes that already exist into a subnet, and check that no wire changed.

``houdini_create_node`` with ``type: subnet`` and ``contents`` lands here. The
work is Houdini's own ``collapseIntoSubnet``. What this adds is the check: every
wire that touched the nodes is read before, followed through the subnet after,
and a wire that no longer arrives is named. Nothing is undone on a mismatch:
the call is one undo step and the artist decides.

The reply names the new network under ``subnet``, never ``path``. ``path`` marks
a node this request created, which the model may delete, and this subnet holds
the artist's own nodes (core/request_scope.py).

hou-free: every Houdini call goes through the nodes the caller hands in.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core.created_nodes import warn_partial
from ..core.errors import SynapseUserError

_log = logging.getLogger(__name__)

PARTLY = "The subnet is only partly done"

#: One wire: (source path, its output index, target path, its input index).
Wire = Tuple[str, int, str, int]


def resolve(find: Any, parent: Any, contents: Any, selected: Any = None) -> List[Any]:
    """The nodes ``contents`` names, by path or by name in ``parent``. Refuses
    before anything changes when one is missing or they span networks.

    ``selection`` alone means what is selected now, from ``selected()``. The
    model's context names only the first five selected nodes, so a list it wrote
    itself would leave the rest behind."""
    if isinstance(contents, str):
        contents = [part for part in contents.replace(",", " ").split() if part]
    if not isinstance(contents, (list, tuple)) or not contents:
        raise SynapseUserError("contents needs the paths of the nodes to put in the subnet.")
    if [str(item).strip().lower() for item in contents] == ["selection"] and selected is not None:
        contents = [node.path() for node in selected()]
        if not contents:
            raise SynapseUserError("Nothing was changed. Nothing is selected in Houdini.")
    nodes, missing = [], []
    for item in contents:
        text = str(item).strip()
        node = find(text) if text.startswith("/") else parent.node(text)
        if node is None:
            missing.append(text)
        elif node not in nodes:
            nodes.append(node)
    if missing:
        raise SynapseUserError("Nothing was changed. No node at: %s." % ", ".join(missing))
    homes = sorted({node.parent().path() for node in nodes})
    if len(homes) > 1:
        raise SynapseUserError(
            "Nothing was changed. A subnet can only take nodes from one network, and these are in %s."
            % ", ".join(homes))
    return nodes


def refuse_materials(nodes: Sequence[Any]) -> None:
    """Refuse, before anything changes, to move a node that a material comes from.

    Houdini's new subnet has its material flag off, so the material leaves the stage with
    no error (22.0.508). Turning the flag on brings it back under the subnet's name, which
    breaks what was bound to the old one. Collapsing a whole material network can also stop
    halfway. The textures and math nodes that feed the shader can move."""
    kept = [node.name() for node in nodes if _makes_material(node)]
    if kept:
        raise SynapseUserError(
            "Nothing was changed. A material comes from %s, and it can drop off the stage or change if "
            "that goes in a subnet. Leave %s out: the texture and math nodes that feed it can go in one."
            % (", ".join(kept), "it" if len(kept) == 1 else "them"))


def _makes_material(node: Any) -> bool:
    if node.type().category().name() != "Vop":
        return False
    kind = next((p for p in node.type().name().split("::") if p.startswith("mtlx")), "")
    if kind.endswith("_surface") or kind in ("mtlxsurfacematerial", "mtlxdisplacement"):
        return True                         # inside a wrapped material their own flag is off
    try:
        return node.isMaterialFlagSet() is True
    except Exception as exc:  # noqa: BLE001 -- this kind of node has no material flag
        _log.debug("collapse: no material flag: %s", exc)
        return False


def _wires(nodes: Sequence[Any]) -> List[Wire]:
    """Every wire into or out of ``nodes``, once each."""
    found = []
    for node in nodes:
        for conn in list(node.inputConnections()) + list(node.outputConnections()):
            source, target = conn.inputNode(), conn.outputNode()
            if source is None or target is None:
                continue        # fed by the network's own input: see _own_inputs
            wire = (source.path(), conn.outputIndex(), target.path(), conn.inputIndex())
            if wire not in found:
                found.append(wire)
    return found


def _own_inputs(nodes: Sequence[Any]) -> int:
    """Wires that come from the enclosing network's own inputs. They cannot be
    followed by node path, so they are counted as not checked."""
    return sum(1 for node in nodes for conn in node.inputConnections()
               if conn.inputNode() is None)


def _source_of(target: Any, index: int, subnet: Any, moved: Any) -> Optional[Tuple[str, int]]:
    """What feeds ``target``'s input, looking through ``subnet`` both ways.
    None when nothing does. LookupError when the way through is not one this
    knows, so the caller says "not confirmed" and never "lost"."""
    conn = next((c for c in target.inputConnections() if c.inputIndex() == index), None)
    if conn is None:
        return None
    source, output = conn.inputNode(), conn.outputIndex()
    if source is None:
        # Inside the subnet, fed by one of the subnet's own inputs.
        indirect = conn.subnetIndirectInput()
        if indirect is None:
            raise LookupError("unknown subnet input")
        return _source_of(subnet, indirect.number(), subnet, moved)
    if source.path() == subnet.path() and target.parent().path() != subnet.path():
        # Outside, fed by the subnet: the node wired to that output inside it.
        # A shader subnet has one output node with an input per output, and its
        # subnetOutputs() names the nodes feeding that one (22.0.508).
        shader = [n for n in subnet.children() if n.type().name().split("::")[0] == "suboutput"]
        if len(shader) == 1:
            return _source_of(shader[0], output, subnet, moved)
        if shader or subnet.type().category().name() == "Vop":
            raise LookupError("unknown shader subnet output")
        ends = list(subnet.subnetOutputs())
        if output < len(ends):
            return _source_of(ends[output], 0, subnet, moved)
        chosen = subnet.parm("outputobj") if subnet.type().category().name() == "Object" else None
        if chosen is not None and output == 0:
            # An object subnet names its output node in a setting (22.0.508). When
            # an input goes straight through it reads "_input1_obj_": not followed.
            inside = subnet.node(chosen.evalAsString())
            if inside is None:
                raise LookupError("unknown object subnet output")
            return inside.path(), 0
        shown = subnet.displayNode() if not ends and output == 0 else None
        if shown is None:
            raise LookupError("unknown subnet output")
        return shown.path(), 0
    if source.parent().path() == subnet.path() and source.path() not in moved:
        # A node Houdini added. A shader subnet's inputs all arrive on one.
        if source.type().name().split("::")[0] != "subinput":
            raise LookupError("unknown node %s" % source.path())
        return _source_of(subnet, output, subnet, moved)
    return source.path(), output


def collapse(nodes: Sequence[Any], name: Optional[str], find: Any) -> Dict[str, Any]:
    """Collapse ``nodes`` and report the subnet, what is in it and its wires.
    The caller holds the undo group."""
    parent = nodes[0].parent()
    before = _wires(nodes)
    unfollowed = _own_inputs(nodes)
    names = [node.name() for node in nodes]
    old_paths = [node.path() for node in nodes]
    displayed = any(_displayed(node) for node in nodes)

    there = {child.path() for child in parent.children()}
    try:
        subnet = (parent.collapseIntoSubnet(tuple(nodes), subnet_name=name) if name
                  else parent.collapseIntoSubnet(tuple(nodes)))
    except Exception as exc:
        # Houdini can raise after it moved the nodes (22.0.508), so look before saying nothing happened.
        made = sorted({child.path() for child in parent.children()} - there)
        gone = [path for path in old_paths if find(path) is None]
        if not made and not gone:
            raise
        partly = SynapseUserError(
            "%s: Houdini reported an error (%s), but the network changed. New: %s. No longer in place: %s. "
            "One Ctrl+Z in Houdini puts it back." % (PARTLY, exc, ", ".join(made) or "nothing",
                                                      ", ".join(gone) or "nothing"))
        warn_partial(partly)
        raise partly from exc

    base = subnet.path()
    moved = {old: "%s/%s" % (base, own) for old, own in zip(old_paths, names)}
    result: Dict[str, Any] = {"subnet": base, "name": subnet.name(), "contains": names}
    if displayed and not _displayed(subnet):
        try:
            subnet.setDisplayFlag(True)      # what was on screen stays on screen
            result["display_kept"] = _displayed(subnet)
        except Exception as exc:  # noqa: BLE001 -- the collapse stands; say it
            _log.debug("collapse: display flag: %s", exc)
            result["display_kept"] = False

    lost, unread = [], unfollowed
    for source, output, target, index in before:
        want = (moved.get(source, source), output)
        try:
            node = find(moved.get(target, target))
            got = _source_of(node, index, subnet, moved.values()) if node is not None else None
        except Exception as exc:  # noqa: BLE001 -- could not follow it: do not vouch
            _log.debug("collapse: wire unread: %s", exc)
            unread += 1
            continue
        if got != want:
            lost.append("%s to %s input %d" % (source, target, index))
    result["wires_checked"] = len(before) + unfollowed - unread
    if lost:
        result["wire_errors"] = lost
        result["note"] = ("The subnet was made, but wires no longer arrive: %d. Tell the artist which, "
                          "and that one Ctrl+Z in Houdini puts the network back." % len(lost))
    elif unread:
        result["note"] = "Wires that could not be followed through the subnet, so are not confirmed: %d." % unread
    return result


def _displayed(node: Any) -> bool:
    try:
        return node.isDisplayFlagSet() is True
    except Exception as exc:  # noqa: BLE001 -- this kind of node has no display flag
        _log.debug("collapse: no display flag: %s", exc)
        return False
