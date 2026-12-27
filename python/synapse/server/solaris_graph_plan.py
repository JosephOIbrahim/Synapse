"""Resolve a Solaris graph and its ports before any scene mutation.

Called only on Houdini's main thread. The same plan feeds preview and execution.
Connection identity follows host.graph_builder: source node and output index.
"""
import json
from functools import lru_cache
from pathlib import Path

from ..core.errors import SynapseUserError


_CONNECTIVITY_DIR = Path(__file__).resolve().parents[1] / "cognitive/tools/data"


@lru_cache(maxsize=2)
def _ordered_inputs_catalog(version):
    """Measured boundaries, only from a catalog stamped for this exact build."""
    try:
        path = _CONNECTIVITY_DIR / ("connectivity_" + version + ".json")
        if not path.is_file():
            path = _CONNECTIVITY_DIR / ("connectivity_" + version.split(".")[0] + ".json")
        catalog = json.loads(path.read_text(encoding="utf-8"))
        return catalog["entries"] if catalog.get("houdini_version") == version else {}
    except (OSError, ValueError, KeyError):
        return {}


def _check_unordered_gaps(bindings, node_types, occupied, hou):
    for nid, slots in occupied.items():
        if not slots or not node_types[nid].hasUnorderedInputs():
            continue
        maximum = max(slots)
        if set(slots) == set(range(maximum + 1)):
            continue
        node = bindings[nid]
        if node is not None:
            boundary = node.numOrderedInputs()
        else:
            key = node_types[nid].category().name() + "/" + node_types[nid].name()
            boundary = _ordered_inputs_catalog(hou.applicationVersionString()).get(key, {}).get("num_ordered_inputs")
        if type(boundary) is not int:
            raise SynapseUserError("Cannot verify input gaps for %s on this Houdini build" % nid,
                                   suggestion="Use contiguous inputs or refresh the live connectivity catalog. Nothing was changed.")
        if {index for index in slots if index >= boundary} != set(range(boundary, maximum + 1)):
            raise SynapseUserError("Unordered inputs on %s cannot contain gaps" % nid,
                                   suggestion="Houdini compacts these ports. Use consecutive input indices. Nothing was changed.")


def _reject_live_cycles(bindings, paths, planned, hou):
    """Include live, unrequested edges when checking the final dependency graph."""
    nodes = {paths[nid]: node for nid, node in bindings.items()}
    final_inputs = {}
    for link in planned:
        target = link["to"]
        if target not in final_inputs:
            node = nodes[target]
            final_inputs[target] = observed_inputs(node) if node is not None else {}
        final_inputs[target][link["input"]] = (link["from"], link["output"])

    def upstream(path):
        if path not in final_inputs:
            node = nodes.get(path) if path in nodes else hou.node(path)
            final_inputs[path] = observed_inputs(node) if node is not None else {}
        return [source for source, _output in final_inputs[path].values()]

    for link in planned:
        pending, visited = [link["from"]], set()
        while pending:
            path = pending.pop()
            if path == link["to"]:
                raise SynapseUserError("Requested connection would create a cycle through %s" % path,
                                       suggestion="Inspect the existing upstream chain. Nothing was changed.")
            if path not in visited:
                visited.add(path)
                pending.extend(upstream(path))


def _reject_cutting_splices(splices, planned):
    """An insert:true wire may only re-route a stream, never cut it.

    For each splice (displaced_socket, new_source, target, index) the exact
    displaced (node path, output index) must feed the new source through this
    graph's planned wires. Different outputs can carry different stages.
    """
    feeds = {}
    for link in planned:
        feeds.setdefault(link["to"], set()).add((link["from"], link["output"]))
    for displaced, new_source, target, index in splices:
        pending, visited = [new_source], set()
        while pending:
            path = pending.pop()
            if path not in visited:
                visited.add(path)
                upstream = feeds.get(path, ())
                if displaced in upstream:
                    break
                pending.extend(source for source, _output in upstream)
        else:
            raise SynapseUserError(
                "insert:true on %s input %d would cut %s output %d out of the stream"
                % (target, index, displaced[0], displaced[1]),
                suggestion=("Wire %s output %d into the first new node so the inserted nodes sit between it and %s, "
                            "or mark the wire replace:true to rewire %s input %d and leave %s unwired there. "
                            "Nothing was changed." % (displaced[0], displaced[1], target,
                                                      target, index, displaced[0])))


def observed_inputs(node):
    """Read occupied input slots; an unavailable source is not an empty slot."""
    result = {}
    for connection in node.inputConnections():
        source = connection.inputNode()
        if source is None:
            # A subnet input is a real occupied boundary, not a missing wire.
            source = connection.subnetIndirectInput()
        if source is None:
            raise SynapseUserError(
                "Cannot resolve an existing input on %s" % node.path(),
                suggestion="Inspect the indirect connection before changing this network.")
        result[connection.inputIndex()] = (source.path(), connection.outputIndex())
    return result


def _fed_by(new, socket, paths, bindings, connections):
    """Whether this graph feeds ``new`` from ``socket`` (node path, output), through new nodes only."""
    seen, queue = set(), [new]
    while queue:
        nid = queue.pop()
        if nid in seen or (bindings[nid] is not None):
            continue
        seen.add(nid)
        for conn in connections:
            if conn["to"] == nid:
                if (paths[conn["from"]], conn.get("output", 0)) == socket:
                    return True
                queue.append(conn["from"])
    return False


def _wire_to_insert_in(conn, slots, taken, paths, bindings, connections):
    """The input of the live target whose wire the new nodes go into, or None.

    ``A -> new -> B`` without an input number, where A feeds B now: the new node belongs in
    that wire. A graph that also asks for ``A -> B`` keeps that wire, so nothing goes into it.
    """
    source, target = conn["from"], conn["to"]
    if bindings[source] is not None or conn.get("insert") is False or conn.get("replace") is True:
        return None
    kept = {(paths[c["from"]], c.get("output", 0)) for c in connections if c["to"] == target}
    found = [index for index, socket in sorted(slots.items())
             if index not in taken and socket not in kept and _fed_by(source, socket, paths, bindings, connections)]
    if len(found) > 1:
        raise SynapseUserError(
            "%s feeds inputs %s of %s, so it isn't clear which wire %s goes into"
            % (slots[found[0]][0], " and ".join(map(str, found)), paths[target], paths[source]),
            suggestion="Give the wire into %s its input number. Nothing was changed." % paths[target])
    return found[0] if found else None


def _way_in(holder, source, target, bindings, connections):
    """The two wires that put the new nodes into the held wire, ready to send."""
    first, seen = source, set()
    while first not in seen:
        seen.add(first)
        first = next((c["from"] for c in connections if c["to"] == first and bindings[c["from"]] is None), first)
    return ('To add %s there, send these wires and no other into it: {"from": "%s", "to": "%s"}, {"from": "%s", "to": "%s"}. '
            "Only to give up %s, use replace:true. Nothing was changed."
            % (source, holder, first, source, target, holder.rsplit("/", 1)[-1]))


def resolve_plan(parent, node_map, sorted_ids, connections, hou, resolve_existing):
    """Return resolved bindings, paths, and an ordered, unambiguous wire plan."""
    bindings, paths, node_types = {}, {}, {}
    claimed_paths = set()
    for nid in sorted_ids:
        spec = node_map[nid]
        name = spec.get("name") or nid
        node = (resolve_existing(parent, spec) if spec.get("existing") else parent.node(name))
        if node is not None:
            if node.parent() != parent:
                raise SynapseUserError("Node %s is outside %s" % (node.path(), parent.path()),
                                       suggestion="Build connections within one network.")
            node_type = node.type()
            if not spec.get("existing"):
                wanted = hou.preferredNodeType(parent.childTypeCategory().name() + "/" + spec["type"], parent)
                if node_type != wanted:
                    raise SynapseUserError("Node %s already has a different type" % node.path(),
                                           suggestion="Choose a distinct node name. Nothing was changed.")
            path = node.path()
        else:
            node_type = hou.preferredNodeType(parent.childTypeCategory().name() + "/" + spec["type"], parent)
            path = parent.path().rstrip("/") + "/" + name
        if node_type is None:
            raise SynapseUserError("Node '%s': there is no node type '%s' in %s"
                                   % (nid, spec.get("type"), parent.path()),
                                   suggestion="Give a type that this network can hold. Nothing was changed.")
        if path in claimed_paths:
            raise SynapseUserError("Multiple graph IDs resolve to %s" % path,
                                   suggestion="Use one graph ID per node. Nothing was changed.")
        claimed_paths.add(path)
        bindings[nid], paths[nid], node_types[nid] = node, path, node_type

    occupied, reserved = {}, {}
    for conn in connections:
        target = conn["to"]
        if target not in occupied:
            node = bindings[target]
            occupied[target] = observed_inputs(node) if node is not None else {}
        if "input" in conn or not node_map[target].get("existing"):
            reserved.setdefault(target, set()).add(conn.get("input", 0))

    planned, claimed, splices = [], set(), []
    graph_paths = set(paths.values())
    for conn in connections:
        source, target = conn["from"], conn["to"]
        output = conn.get("output", 0)
        desired = (paths[source], output)
        slots = occupied[target]
        protected = bool(node_map[target].get("existing"))
        if protected and "input" not in conn:
            # Reserve explicit slots first, so input order in the JSON cannot
            # make an implicit append steal a later explicit destination.
            # An existing match is reusable only if no explicit wire reserves it.
            matching = [index for index, value in slots.items()
                        if value == desired and index not in reserved.get(target, set())]
            between = None if matching else _wire_to_insert_in(
                conn, slots, reserved.get(target, set()) | {i for t, i in claimed if t == target},
                paths, bindings, connections)
            if matching:
                index = min(matching)
            elif between is not None:
                index = between
            else:
                index = 0
                while index in slots or index in reserved.get(target, set()):
                    index += 1
        else:
            index = conn.get("input", 0)
        ports = node_types[target].maxNumInputs()
        if protected and "input" not in conn and slots and 0 < ports <= index:
            # Counting on to a free input ran past the last one: say what is in the way instead.
            raise SynapseUserError(
                "%s has no free input: %s" % (paths[target], ", ".join(
                    "input %d is connected to %s" % (i, slots[i][0]) for i in sorted(slots)[:4])),
                suggestion=_way_in(slots[0][0], source, target, bindings, connections) if len(slots) == 1 and 0 in slots else (
                    "To put new nodes into one of those wires, wire the first one after the node that is "
                    "connected there now. To give up a wire, set its input number and replace:true. Nothing was changed."))
        if index >= ports or output >= node_types[source].maxNumOutputs():
            raise SynapseUserError("Connection %s[%d] -> %s[%d] exceeds the live node's port count"
                                   % (paths[source], output, paths[target], index),
                                   suggestion="Inspect the node's available ports. Nothing was changed.")
        key = (target, index)
        if key in claimed:
            raise SynapseUserError("Multiple connections claim %s input %d" % (paths[target], index),
                                   suggestion="Give each requested wire a distinct input. Nothing was changed.")
        prior = slots.get(index)
        # Opt-in splice (insert between existing A -> B): a wire marked
        # insert:true may replace an occupied input, but only when the node it
        # displaces is itself in this graph -- and (checked below, once the
        # whole plan is known) upstream of the new source, so the stream is
        # re-routed through the new nodes and never cut.
        # A new node wired between the two ends of a live wire (A -> new -> B, where A feeds
        # that input of B now) is an insert, whether or not the wire says so.
        splice = (prior is not None and prior[0] != desired[0] and prior[0] in graph_paths
                  and (conn.get("insert") is True
                       or ("insert" not in conn and conn.get("replace") is not True and bindings[source] is None
                           and _fed_by(source, prior, paths, bindings, connections))))
        # Explicit rewire (replace:true): the occupied input takes the new
        # source even when that leaves the old upstream feeding nothing. The
        # handler names any node it orphans. Step 3b, 2026-12-09: a fan-out ->
        # chain rewire failed 9 times without this.
        replace = (conn.get("replace") is True and prior is not None
                   and prior != desired and not splice)
        if (prior is not None and not splice and not replace
                and (prior[0] != desired[0] or (protected and prior != desired))):
            raise SynapseUserError("Input %d of %s is already connected to %s output %d"
                                   % (index, paths[target], prior[0], prior[1]),
                                   suggestion=_way_in(prior[0], source, target, bindings, connections) if (
                                       protected and ports == 1 and bindings[source] is None) else (
                                               "Choose an unused input or omit input to append to an existing node. "
                                               "To insert between two existing nodes, reference both with "
                                               "existing:true and mark the wire into the downstream one insert:true. "
                                               "To rewire this input anyway, mark the wire replace:true (the old "
                                               "upstream is then named if it feeds nothing). Nothing was changed."))
        if splice:
            splices.append((prior, desired[0], paths[target], index))
        claimed.add(key)
        slots[index] = desired
        planned.append({"from_id": source, "to_id": target, "from": paths[source],
                        "to": paths[target], "input": index, "output": output,
                        "changed": prior != desired,
                        "displaced": prior[0] if splice else None,
                        "replaced": prior[0] if replace else None})
    _reject_cutting_splices(splices, planned)
    _check_unordered_gaps(bindings, node_types, occupied, hou)
    _reject_live_cycles(bindings, paths, planned, hou)
    return {"bindings": bindings, "paths": paths, "connections": planned}


def observed_display(parent):
    """Report the actual display flag, or unknown if the host cannot read it."""
    try:
        nodes = parent.children()
        readable = [node for node in nodes if callable(getattr(node, "isDisplayFlagSet", None))]
        if nodes and not readable:
            return None, False
        return next((node.path() for node in readable if node.isDisplayFlagSet()), None), True
    except Exception:
        return None, False
