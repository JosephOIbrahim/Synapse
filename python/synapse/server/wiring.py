"""What a wire changes besides the wire: the display, and what to call it.

**The display follows the chain.** In a SOP or LOP network a node SYNAPSE makes
and wires after the node on display is the new result, but Houdini leaves the
display where it was, so the artist saw the old geometry and a reply that said
the work was done. :func:`follow` moves the display (and the SOP render flag,
when the same node held it) to the end of what was just wired. It moves only
when the wire put the target downstream of the display, and only onto nodes
SYNAPSE made for this request; a wire between the artist's own nodes leaves
their view alone. The caller's undo group holds the wire and the move, so one
undo puts both back.

**An input has a name.** ``target_input: 1`` says nothing about a Copy to
Points. :func:`input_facts` gives the number, the name and the label, and
:func:`input_index` takes a name as well as a number.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from ..core.errors import SynapseUserError

_log = logging.getLogger(__name__)

#: Nodes walked upstream before the display is left alone.
_WALK = 4000
_NETWORKS = ("Sop", "Lop")


def _display_node(target):
    """(network, the node on display) for a SOP or LOP target, else (None, None)."""
    network = target.parent()
    if network is None or network.childTypeCategory().name() not in _NETWORKS:
        return None, None
    current = network.displayNode()
    if current is None or not isinstance(current.path(), str):
        return None, None
    return network, current


def _is_upstream(node, of) -> bool:
    wanted, seen, todo = node.path(), set(), [of]
    while todo and len(seen) < _WALK:
        here = todo.pop()
        for source in here.inputs() or ():
            if source is None or source.path() in seen:
                continue
            if source.path() == wanted:
                return True
            seen.add(source.path())
            todo.append(source)
    return False


def _end_of_chain(node, ours: Callable[[Any], bool]):
    """The last of our nodes on the single line of wires that leaves ``node``."""
    seen = {node.path()}
    while True:
        after = [n for n in node.outputs() or () if n is not None]
        if len(after) != 1 or after[0].path() in seen or not ours(after[0]):
            return node
        node = after[0]
        seen.add(node.path())


def watch(target):
    """Call before the wire: the node on display if ``target`` isn't downstream
    of it yet, else None. Pass the answer to :func:`follow`."""
    try:
        _network, current = _display_node(target)
        if current is None or current.path() == target.path() or _is_upstream(current, target):
            return None
        return current
    except Exception as exc:  # noqa: BLE001 -- the wire is what was asked for
        _log.debug("display not watched: %s", exc)
        return None


def follow(before, target, ours: Callable[[Any], bool]) -> Dict[str, Any]:
    """Call after the wire, in the same undo group. Returns receipt keys."""
    if before is None:
        return {}
    try:
        network, current = _display_node(target)
        if (current is None or current.path() != before.path()
                or not ours(target) or not _is_upstream(current, target)):
            return {}
        tip = _end_of_chain(target, ours)
        if tip.type().maxNumOutputs() == 0:
            return {}           # a render node: nothing comes out of it to look at
        rendered = getattr(network, "renderNode", lambda: None)()
        tip.setDisplayFlag(True)
        if rendered is not None and rendered.path() == before.path() and hasattr(tip, "setRenderFlag"):
            tip.setRenderFlag(True)
        if tip.isDisplayFlagSet():
            return {"display": "set", "display_node": tip.path(), "display_was": before.path()}
        return _not_shown(before.path())
    except Exception as exc:  # noqa: BLE001 -- the wire landed; say the view did not follow
        _log.debug("display did not follow: %s", exc)
        return _not_shown(before.path())


def _not_shown(shown: str) -> Dict[str, Any]:
    return {"display": "not_set", "display_node": shown}


def hides(node) -> Optional[str]:
    """Why ``node`` should not take the display: what is shown now would be gone, because it doesn't
    reach ``node``. None when nothing is lost, or when that can't be read. A SOP that needs no input
    makes something of its own, as from Houdini's Tab menu, so it may."""
    try:
        network, current = _display_node(node)
        if current is None or current.path() == node.path() or _is_upstream(current, node):
            return None
        shown, new = current.path(), node.path()
        if _is_upstream(node, current):
            return ("%s already feeds %s, which is on display, so its work shows there. The display stays on %s."
                    % (new, shown, shown))
        if network.childTypeCategory().name() == "Sop" and node.type().minNumInputs() < 1:
            return None
        source = next((n.path() for n in node.inputs() or () if n is not None), None)
        if source is None:
            how = ("wire it into the chain with houdini_connect_nodes: where the artist asked for it, or from %s to %s"
                   % (shown, new))
        else:
            how = ("wire %s with houdini_connect_nodes into the node that %s feeds, or feed it from %s"
                   % (new, source, shown))
        return ("Nothing was changed. %s is beside the chain that ends in %s, so showing it would hide all of that. "
                "It isn't done yet: %s. The display then follows." % (new, shown, how))
    except Exception as exc:  # noqa: BLE001 -- a view that can't be read is no reason to refuse
        _log.debug("display not compared: %s", exc)
        return None


def no_longer_shown(node) -> Dict[str, Any]:
    """Call before ``node`` takes the display: what goes out of view with it."""
    try:
        _network, current = _display_node(node)
        if current is None or current.path() == node.path() or _is_upstream(current, node):
            return {}
        return {"display_was": current.path(),
                "display_note": "%s is no longer shown: say so. To show both, wire both into a merge." % current.path()}
    except Exception as exc:  # noqa: BLE001 -- the flag is what was asked for
        _log.debug("display not compared: %s", exc)
        return {}


def is_the_one_asked_for(type_name: str, asked: Optional[str]) -> bool:
    """Whether a new node is the light, camera, null or material the request asked for."""
    base = str(type_name).split("::")[0]
    return base.endswith("light") if asked == "light" else (
        asked is not None and base == {"material": "materiallibrary"}.get(asked, asked))


def scene_kept(source, target, index: int, ours: Callable[[Any], bool]):
    """Call before a wire that takes the place of another one in /stage: ``(top, old, output)`` when the
    new nodes that end in ``source`` only add to what comes in and nothing feeds them. Wired into ``top``
    too, the old source still reaches ``target``. Else None."""
    from .graph_reading import only_adds
    from .solaris_graph_plan import observed_inputs
    try:
        held = observed_inputs(target).get(index)
        old = next((n for n in target.inputs() if n is not None and held and n.path() == held[0]), None)
        network = target.parent()
        if (old is None or old.path() == source.path() or old.parent() != network or source.parent() != network
                or network.childTypeCategory().name() != "Lop" or _is_upstream(source, old)):
            return None
        top, seen = source, set()
        while ours(top) and only_adds(top.type().name()) and top.path() not in seen:
            seen.add(top.path())
            above = [n for n in top.inputs() or () if n is not None]
            if not above:
                return (top, old, held[1]) if top.type().maxNumInputs() > 0 else None
            if len(above) > 1:
                return None
            top = above[0]
    except Exception as exc:  # noqa: BLE001 -- unread: the wire goes in as it was asked for
        _log.debug("connect: the wire that was there was not read: %s", exc)
    return None


def _before_the_render(node, network, current) -> Dict[str, Any]:
    """A new light or camera into the wire before the render settings that end the chain on display."""
    from .graph_reading import _LENS_OR_LIGHT
    from .handlers_solaris_graph import _render_end
    end = _render_end(network, current) if _LENS_OR_LIGHT.search(node.type().name().split("::")[0]) else None
    if not end:
        return {}
    children = {child.path(): child for child in network.children()}
    before, after = children[end[0]], children[end[-1]]
    node.setInput(0, before, 0)
    after.setInput(0, node, 0)
    return {"display": "kept", "display_node": current.path(), "wired_after": before.path(), "wired_before": after.path(),
            "place_note": "No place was asked for, so it went between %s and %s, where the render gets it. It is wired; "
                          "do not wire it again." % (before.path(), after.path())}


def into_view(node) -> Dict[str, Any]:
    """Wire a new, loose LOP after the node on display and show it, or a light or camera before the
    render settings there. For a request that names no place: a LOP that nothing goes through changes nothing in the scene. {} when it can't be done."""
    wired: Dict[str, Any] = {}
    try:
        network, current = _display_node(node)
        if (current is None or network.childTypeCategory().name() != "Lop" or current.path() == node.path()
                or current.parent() != network or current.type().maxNumOutputs() < 1
                or node.type().maxNumInputs() < 1 or any(node.inputs() or ())):
            return {}
        placed = _before_the_render(node, network, current)
        if placed:
            return placed
        rendered = getattr(network, "renderNode", lambda: None)()
        node.setInput(0, current, 0)
        wired = dict(_not_shown(current.path()), wired_after=current.path())
        node.setDisplayFlag(True)
        if rendered is not None and rendered.path() == current.path() and hasattr(node, "setRenderFlag"):
            node.setRenderFlag(True)
        return {"display": "set" if node.isDisplayFlagSet() else "not_set", "display_node": node.path(),
                "display_was": current.path(), "wired_after": current.path(),
                "place_note": "No place was asked for, so it went after the node on display. It is wired; do not wire it again."}
    except Exception as exc:  # noqa: BLE001 -- the node was made; its place is extra
        _log.debug("the new node was not placed: %s", exc)
        return wired


def not_in_view(node) -> Dict[str, Any]:
    """For a new SOP or LOP while another node is on display: where the view is."""
    try:
        network, current = _display_node(node)
        if current is None or current.path() == node.path():
            return {}
        if network.childTypeCategory().name() == "Lop":
            return dict(_not_shown(current.path()), display_note=(
                "Not wired in, so it changes nothing in the scene yet. With houdini_connect_nodes, wire it "
                "where it was asked for, or from display_node to it."))
        if node.type().minNumInputs() < 1:
            return dict(_not_shown(current.path()), display_note=(
                "Not in view yet. To show it with display_node, wire both into a merge. To show it alone, "
                "set flags {\"display\": true} on it."))
        return dict(_not_shown(current.path()), display_note=(
            "Not in view yet. Wire it where it was asked for, or from display_node to it."))
    except Exception as exc:  # noqa: BLE001 -- the node was made; the view is extra
        _log.debug("display not read: %s", exc)
        return {}


def _names(node, getter: str) -> list:
    try:
        return [n for n in (getattr(node, getter)() or ())]
    except Exception as exc:  # noqa: BLE001 -- a node without named inputs
        _log.debug("%s unavailable: %s", getter, exc)
        return []


def input_index(target, wanted) -> int:
    """``wanted`` as an input number: a number, or an input's name or label."""
    if not isinstance(wanted, str) or wanted.strip().lstrip("-").isdigit():
        return int(wanted)
    names, labels = _names(target, "inputNames"), _names(target, "inputLabels")
    for listed in (names, labels):
        folded = [str(n).casefold() for n in listed]
        if folded.count(wanted.strip().casefold()) == 1:
            return folded.index(wanted.strip().casefold())
    raise ValueError("Nothing was wired. %s has no input called %r. Its inputs: %s."
                     % (target.path(), wanted, listing(names) or "not named"))


def output_index(source, wanted) -> int:
    """``wanted`` as an output number: a number, or an output's name or label."""
    if not isinstance(wanted, str) or wanted.strip().lstrip("-").isdigit():
        return int(wanted)
    names, labels = _names(source, "outputNames"), _names(source, "outputLabels")
    for listed in (names, labels):
        folded = [str(n).casefold() for n in listed]
        if folded.count(wanted.strip().casefold()) == 1:
            return folded.index(wanted.strip().casefold())
    raise ValueError("Nothing was wired. %s has no output called %r. Its outputs: %s."
                     % (source.path(), wanted, listing(names) or "not named"))


def unnamed_input_note(target) -> str:
    """What to say when a shader got a wire and the caller named no input, or "".

    A Pxr Surface has over a hundred inputs. A wire meant for its color went into the
    first one, and the sand rendered grey with no message (2026-12-24)."""
    names = _names(target, "inputNames")
    try:
        shader = target.type().category().name() == "Vop"
    except Exception as exc:  # noqa: BLE001 -- a stand-in, or a node just replaced
        _log.debug("node category unavailable: %s", exc)
        return ""
    if not shader or len(names) < 2:
        return ""
    return ("No target_input was given, so the wire went into input 0, %s. If the artist named another "
            "input, connect again with target_input set to that name." % names[0])


def listing(names, limit: int = 12) -> str:
    text = ", ".join("%d %s" % pair for pair in enumerate(names[:limit]))
    return text + (", ... %d more" % (len(names) - limit) if len(names) > limit else "")


def input_facts(target, index: int) -> Dict[str, Any]:
    """``{"input": "1 b (Second geometry)"}``, or ``{}`` when it has no name."""
    def at(getter) -> Optional[str]:
        listed = _names(target, getter)
        value = listed[index] if 0 <= index < len(listed) else None
        return value if isinstance(value, str) and value else None

    name, label = at("inputNames"), at("inputLabels")
    if not name and not label:
        return {}
    text = "%d %s" % (index, name or label)
    return {"input": text + (" (%s)" % label if name and label and label != name else "")}


def input_paths(target) -> Optional[list]:
    """What each input holds, or None when it can't be read."""
    try:
        wired = target.inputs()
    except Exception as exc:  # noqa: BLE001 -- unread isn't dropped
        _log.debug("inputs unavailable: %s", exc)
        return None
    return [n.path() if n is not None else None for n in wired] if isinstance(wired, (tuple, list)) else None


def kept_at(source, target, index: int, before) -> int:
    """The input that holds the wire just made, read back from ``target``.

    A Merge closes gaps, so it can be a lower one than was asked for. ``before`` is what
    :func:`input_paths` gave before the wire. Raises when Houdini dropped it without an error."""
    paths = input_paths(target)
    if paths is None:
        return index
    if index < len(paths) and paths[index] == source.path():
        return index
    if paths.count(source.path()) > (before or []).count(source.path()):
        return paths.index(source.path())
    holds = paths[index] if index < len(paths) else None
    raise SynapseUserError(
        "Houdini didn't keep the wire from %s to input %d of %s: %s." % (
            source.path(), index, target.path(), "that input holds %s" % holds if holds else "that input is empty"),
        suggestion="Check which inputs %s has with inspect_node, then wire one of those." % target.name())


def source_at(target, index: int) -> Optional[str]:
    """The path of the node on that input now, or None."""
    try:
        wired = target.inputs() or ()
        path = wired[index].path() if 0 <= index < len(wired) and wired[index] is not None else None
        return path if isinstance(path, str) else None
    except Exception as exc:  # noqa: BLE001 -- extra detail for the receipt
        _log.debug("inputs unavailable: %s", exc)
        return None
