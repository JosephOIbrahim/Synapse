"""Acting on nodes deep inside: refuse before touching, and build where asked.

A value inside a locked asset can't be typed. Houdini only says so when the
write is tried, and names no setting that would do the job. The one check here
runs before any write, and names the asset's slider only when setting that
slider does exactly what was asked.

Also here: finding a node by path through an asset Houdini has not loaded, the
Material Library a new material belongs in, the setting a ``write_source`` edit
really lands on, and how many networks Flow leaves alone.

hou-free: ``hou`` or a node is handed in.
"""
from __future__ import annotations

import logging
from typing import Any, List, Sequence, Tuple

from ..core.errors import NodeNotFoundError, SynapseUserError
from ..dive import trace, walk
from . import deep_path, locked_hda

_log = logging.getLogger(__name__)

#: An error reply is cut at 300 characters. The rest is room for what is put in front.
REFUSAL_CHARS = 270
_SHORT_NAME = 32

SET, EXPRESSION, NOTHING, UNKNOWN = "set", "expression", "nothing", "unknown"
_TAILS = {
    SET: "Set %s instead.",
    EXPRESSION: "It is driven through an expression by %s.",
    NOTHING: "No setting on the asset drives it.",
    UNKNOWN: "Whether a setting on the asset drives it could not be told.",
}


# -- finding a node by path ----------------------------------------------------

def lookup(hou: Any, path: str) -> Tuple[Any, str]:
    """``hou.node(path)``, going down through unloaded assets. ``(node, "")`` or
    ``(None, why)``; ``why`` is ``""`` when there is nothing to add."""
    node = hou.node(path)
    if node is not None:
        return node, ""
    try:
        node, why = deep_path.node_at(hou, path)
    except Exception as exc:  # noqa: BLE001 -- the plain "not found" still stands
        _log.debug("deep_hands: %s could not be walked: %s", path, exc)
        return None, ""
    return node, "" if why.startswith("Couldn't find a node at") else why


def missing(path: str, why: str = "", suggestion: str = "") -> NodeNotFoundError:
    """The not-found error, naming the last level that does exist when known."""
    error = NodeNotFoundError(path, suggestion=suggestion)
    if why:
        named = suggestion.startswith("Children at that path:")
        error.args = (why if not suggestion else "%s. %s" % (why, suggestion) if named
                      else "%s. Did you mean '%s'?" % (why, suggestion),)
    return error


def need(hou: Any, path: str) -> Any:
    node, why = lookup(hou, path)
    if node is None:
        raise missing(path, why)
    return node


# -- the check before a write --------------------------------------------------

def is_shut(node: Any) -> bool:
    """Whether ``node`` is inside a locked asset and not in an editable network."""
    return locked_hda._inside_locked(node)


def _asset(node: Any) -> Any:
    """The outermost locked asset that shuts ``node``, else ``node`` itself. An asset
    around an editable network the node is in does not shut it."""
    found, at = node, node.parent()
    while at is not None:
        if locked_hda.is_locked_hda(at):
            found = at
        if not is_shut(at):
            break
        at = at.parent()
    return found


def _end_of_link(parm: Any) -> Any:
    """The typed setting a plain channel link leads out to, or None."""
    held = walk.holder(parm)
    return held.parm if held.through and not held.driven else None


def _can_set(parm: Any) -> bool:
    """Whether the artist can type into ``parm``."""
    if is_shut(parm.node()) or walk.ask(parm, "isLocked", False):
        return False
    done: set = set()
    return walk.greyed(parm, done) is not True and walk.hidden(parm, done) is not True


def _only_one_reader(parm: Any, hou: Any) -> Any:
    """Whether each link from ``parm`` out to its source has no other follower.
    None when that can't be read."""
    held = walk.holder(parm)
    for path in [*held.through[1:], held.parm.path()]:
        target = hou.parm(path)
        readers = walk.ask(target, "parmsReferencingThis")
        if readers is None:
            return None
        if len([r for r in readers if r.path() != path]) != 1:
            return False
    return True


def _through_code(parm: Any, hou: Any) -> Tuple[str, Any]:
    """Which setting outside drives ``parm`` by way of an expression."""
    answer = trace.trace(parm, hou=hou)
    node_path = parm.node().path()
    outside = [s for s in answer.steps
               if s.setting and s.setting != parm.path() and not s.locked]
    around = [s for s in outside if node_path.startswith(s.path + "/")]
    if around:
        depth = min(s.depth for s in around)
        outside = [s for s in around if s.depth == depth]
    names = sorted({s.setting for s in outside})
    if len(names) == 1:
        return EXPRESSION, hou.parm(names[0])
    if not names and answer.state == "proven":
        return NOTHING, None
    return UNKNOWN, None


def _driver(parm: Any, hou: Any) -> Tuple[str, Any]:
    """``(kind, setting)``: what, outside the locked asset, drives ``parm``."""
    try:
        end = _end_of_link(parm)
        if end is None:
            return _through_code(parm, hou)
        if is_shut(end.node()):
            return NOTHING, None
        one = _only_one_reader(parm, hou)
        if one is None or end.eval() != parm.eval():
            return UNKNOWN, None
        # A slider that drives other settings too, or can't be typed into, is named
        # but not offered: setting it would not do what was asked.
        return (SET if one and _can_set(end) else EXPRESSION), end
    except Exception as exc:  # noqa: BLE001 -- the refusal stands without a slider
        _log.debug("deep_hands: driver of a setting could not be read: %s", exc)
        return UNKNOWN, None


def _one_path(settings: List[Any]) -> str:
    """One path for the settings behind each part of a write, or ``""``."""
    paths = [s.path() for s in settings]
    if len(set(paths)) == 1:
        return paths[0]
    whole = settings[0].tuple()
    if [p.path() for p in whole] != paths:
        return ""
    return "%s/%s" % (settings[0].node().path(), whole.name())


def _verdict(parms: Sequence[Any], hou: Any) -> Tuple[str, str]:
    """``(kind, path of the setting)`` for a write of all of ``parms``."""
    found = [_driver(parm, hou) for parm in parms]
    kinds = {kind for kind, _ in found}
    if len(kinds) != 1:
        return UNKNOWN, ""
    kind = kinds.pop()
    if kind not in (SET, EXPRESSION):
        return kind, ""
    path = _one_path([setting for _, setting in found])
    return (kind, path) if path else (UNKNOWN, "")


def _short(text: str, room: int = _SHORT_NAME) -> str:
    return text if len(text) <= room else text[:room - 3] + "..."


def _refusal_text(node: Any, kind: str, setting: str) -> str:
    """The whole refusal, shortened in steps until it fits an error reply."""
    asset = _asset(node).path()
    brief = ".../" + _short(asset.rsplit("/", 1)[-1])
    name = node.name()
    tail = _TAILS[kind] % setting if "%s" in _TAILS[kind] else _TAILS[kind]
    tails = [tail]
    if setting:
        where, _, leaf = setting.rpartition("/")
        tails.append(_TAILS[kind] % ("%s on %s" % (_short(leaf), _short(where.rsplit("/", 1)[-1]))))
    for said in tails:
        for who, where in ((name, asset), (name, brief), (_short(name), brief)):
            text = "%s is inside the locked asset %s. Nothing was written. %s" % (who, where, said)
            if len(text) <= REFUSAL_CHARS:
                return text
    return text


def _writes_source(parm: Any) -> bool:
    """Whether ``write_source`` writes the outside slider of a plain link here."""
    from .parm_authored import keyframe_count, reference_source
    end = _end_of_link(parm)
    return (end is not None and reference_source(parm) == end
            and not keyframe_count(end) and _can_set(end))


def refusal(node: Any, parms: Sequence[Any], mode: str, hou: Any) -> str:
    """Why nothing may be written to ``parms`` of ``node``, or ``""``."""
    if not is_shut(node):
        return ""
    if mode == "write_source" and parms:
        try:
            if all(map(_writes_source, parms)):
                return ""
        except Exception as exc:  # noqa: BLE001 -- unsure means refuse
            _log.debug("deep_hands: write_source not confirmed: %s", exc)
    kind, setting = _verdict(parms, hou) if parms else (UNKNOWN, "")
    return _refusal_text(node, kind, setting)


def check(node: Any, parms: Sequence[Any], mode: str, hou: Any) -> None:
    """Raise the refusal. Call before anything is touched."""
    text = refusal(node, parms, mode, hou)
    if text:
        raise SynapseUserError(text, nothing_written=True)


def refusal_for_entries(node: Any, entries, mode: str, hou: Any, aliases) -> str:
    """:func:`refusal` for set_parm's ``parms`` form, before any name is repaired
    or any list is made longer. A name not found as written leaves the slider untold."""
    if not is_shut(node):
        return ""
    parms: List[Any] = []
    for name, value in entries:
        found = _parts(node, name, value, aliases)
        if not found:
            return _refusal_text(node, UNKNOWN, "")
        parms += found
    return refusal(node, parms, mode, hou)


def _parts(node: Any, name: str, value: Any, aliases) -> List[Any]:
    """The settings a write of ``value`` to ``name`` lands on."""
    for spelled in (name, aliases.get(name.lower())):
        if not spelled:
            continue
        one, whole = node.parm(spelled), node.parmTuple(spelled)
        if whole is not None and (one is None or (isinstance(value, (list, tuple)) and len(whole) > 1)):
            return list(whole)
        if one is not None:
            return [one]
    return []


def refuse_build(network: Any) -> None:
    """The same plain refusal before a node is made in a locked network."""
    owner = locked_hda.locked_owner(network)
    if owner is None:
        return
    raise SynapseUserError(
        "%s is inside the locked asset %s. Nothing was written. Build it outside that asset."
        % (_short(network.name()), owner.path()), nothing_written=True)


# -- the Material Library a material belongs in --------------------------------

def library_of(hou: Any, path: Any) -> Any:
    """The Material Library ``path`` names, or that holds the material or shader
    it names. None otherwise."""
    node = lookup(hou, path)[0] if path else None
    here = node
    while node is not None:
        if locked_hda.type_base(node) == "materiallibrary":
            return node
        if locked_hda._category_name(here) != "Vop":
            return None
        node = node.parent()
    return None


def free_name(library: Any, name: str) -> Tuple[str, str]:
    """``(name, the library's path for materials)``. The name is taken by no node in
    the library and no prim already on its stage."""
    parm = library.parm("matpathprefix")
    prefix = (str(parm.eval() or "") if parm is not None else "") or "/materials/"
    prefix = prefix.rstrip("/")
    try:
        stage = library.stage()
    except Exception as exc:  # noqa: BLE001 -- the node names are still checked
        _log.debug("deep_hands: stage of %s unread: %s", library.path(), exc)
        stage = None

    def taken(candidate: str) -> bool:
        if library.node(candidate) is not None:
            return True
        prim = stage.GetPrimAtPath("%s/%s" % (prefix, candidate)) if stage else None
        return bool(prim)

    found, number = name, 0
    while taken(found):
        number += 1
        found = "%s%d" % (name, number)
    return found, prefix


def library_note(library: Any, asked: str, name: str, category: Any) -> str:
    note = "Built in the existing Material Library %s as %s. No new library was made." % (library.path(), name)
    if name != asked:
        note += " %s was taken." % asked
    if category:
        note += " The library's own material path was kept, so category was not used."
    return note


# -- saved decisions -----------------------------------------------------------

def driven_edits(hou: Any, edits: List[dict]) -> List[dict]:
    """The edits a ``write_source`` call also makes: the settings its values land on."""
    from .parm_authored import reference_source
    out: List[dict] = []
    for edit in edits:
        if edit.get("write_source") is not True:
            continue
        node = lookup(hou, edit["node"])[0]
        if node is None:
            continue
        value = edit.get("value")
        parms = _parts(node, str(edit.get("parm")), value, {})
        values = list(value) if isinstance(value, (list, tuple)) else [value] * len(parms)
        sources = [reference_source(p) for p in parms]
        for source, one in zip(sources, values):
            if source is not None:
                out.append({"op": "set_parm", "node": source.node().path(), "parm": source.name(), "value": one})
        if len(sources) > 1 and None not in sources and _one_path(sources):
            path = _one_path(sources)
            where, _, name = path.rpartition("/")
            out.append({"op": "set_parm", "node": where, "parm": name, "value": value})
    return out


# -- Flow ----------------------------------------------------------------------

def below_line(hou: Any, network: str) -> str:
    """One line for the networks below ``network`` where SYNAPSE made nodes, or ``""``."""
    from . import network_flow
    base = network.rstrip("/") + "/"
    homes = {path.rpartition("/")[0] for path in network_flow._made if path.startswith(base)}
    homes.discard(network.rstrip("/"))
    count = sum(1 for home in homes if network_flow.owned_nodes(hou, home))
    if not count:
        return ""
    return "%d network%s below this one %s not arranged." % (
        count, "" if count == 1 else "s", "was" if count == 1 else "were")
