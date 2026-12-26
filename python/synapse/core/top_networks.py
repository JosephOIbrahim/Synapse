"""What is a TOP network, wherever it sits.

A network's own category follows its parent: "Object" in /obj, "TopNet" in /tasks, "Lop" in
/stage, "Driver" in /out and "Sop" inside a geometry (measured in Houdini 22.0.508). What it
holds is "Top" in all five, so that is what is asked here. Imports no Houdini.
"""


def is_top_network(node) -> bool:
    """A network that cooks TOP nodes. A TOP subnet or asset inside one cooks in its owner's graph."""
    own = node.type().category().name()
    if own == "Top":
        return node.type().name().split("::")[0] == "topnet"
    return own == "TopNet" or bool(node.isNetwork() and node.childTypeCategory().name() == "Top")


def graph_context(node):
    """The PDG graph a TOP network or node cooks in, or None.

    Inside a geometry the network is a SopNode without the call; its TOP nodes have it. A
    network nested in it answers with a graph of its own.
    """
    ask = getattr(node, "getPDGGraphContext", None)
    if callable(ask):
        return ask()
    for child in node.children() if is_top_network(node) else ():
        ask = getattr(child, "getPDGGraphContext", None)
        if callable(ask) and not is_top_network(child):
            return ask()
    return None
