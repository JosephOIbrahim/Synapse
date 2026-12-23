"""One safe fix for a fault the shader checks found, applied when asked.

``houdini_set_parm`` with ``node`` and ``repair: true``. The caller names the
node and nothing else: the checks run again here, on the scene as it is now,
and only a fault with a single safe answer is changed. A data map read as a
colour is set to the reader's own "no conversion" setting; a bypassed node in
the chain is switched back on. After the write the checks run once more, so the
reply says what the network shows and not what was intended.

A normal map with no normal map node is not repaired. Nothing in the network
says whether that texture holds tangent normals or a height, and each needs a
different node.

hou-free: every Houdini call goes through the nodes the caller hands in.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from synapse.server import locked_hda, shader_read

#: How each kind of texture node spells "do not convert", in order.
_NO_CONVERSION = ("raw", "linear")


class NothingToRepair(ValueError):
    """The node has no fault with one safe fix. Nothing was written."""


def facts(node: Any) -> Dict[str, List[str]]:
    """``{node path: what the checks observe}`` for the network ``node`` is in.
    Textures on disk are left out: a repair changes none of them."""
    out: Dict[str, List[str]] = {}
    for at, fact in shader_read.checks(node.parent().children(), None):
        out.setdefault(at.path(), []).append(fact)
    return out


def _raw_token(parm: Any) -> Optional[str]:
    tokens = [str(t) for t in parm.menuItems()]
    for wanted in _NO_CONVERSION:
        for token in tokens:
            if token.casefold() == wanted:
                return token
    return None


def plan(node: Any) -> Dict[str, Any]:
    """The set_parm arguments that repair ``node``, with ``fact``, the fault
    they answer, and ``before``, every fault in its network."""
    if not shader_read.is_vop(node) or node.parent() is None:
        raise NothingToRepair("%s is not a shader node. Nothing was written." % node.path())
    owner = locked_hda.locked_owner(node)
    if owner is not None:
        raise NothingToRepair("%s is inside the locked asset %s, so it is not changed here. "
                              "Nothing was written." % (node.path(), owner.path()))
    before = facts(node)
    here = before.get(node.path(), [])
    names, wrong = shader_read.not_raw(node, shader_read.feeds_into(node))
    if wrong in here:
        tokens = {name: _raw_token(node.parm(name)) for name in names}
        if all(tokens.values()):
            return {"args": {"parms": tokens}, "fact": wrong, "before": before}
        raise NothingToRepair("%s has no setting that leaves the values unconverted. "
                              "Nothing was written." % node.path())
    if shader_read.BYPASSED in here:
        return {"args": {"flags": {"bypass": False}}, "fact": shader_read.BYPASSED,
                "before": before}
    if here:
        raise NothingToRepair("%s: %s. That has no single safe fix; the choice is the artist's. "
                              "Nothing was written." % (node.path(), "; ".join(here)))
    raise NothingToRepair("The shader checks find nothing wrong on %s now. "
                          "Nothing was written." % node.path())


def outcome(node: Any, planned: Dict[str, Any]) -> Dict[str, Any]:
    """What the checks say after the write. ``repair_note`` is for the reply;
    panel/model_reply.py never drops a key containing "note"."""
    after = facts(node)
    left = after.get(node.path(), [])
    fixed = planned["fact"] not in left
    known = {(path, fact) for path, found in planned["before"].items() for fact in found}
    new = ["%s: %s" % (path, fact) for path, found in after.items() for fact in found
           if (path, fact) not in known]
    lines = [("Checked again after the change: that fault is gone." if fixed else
              "Checked again after the change: the fault is still there.")]
    if left and fixed:
        lines.append("Still found on this node: %s." % "; ".join(left))
    if new:
        lines.append("New since the change: %s." % "; ".join(new))
    library = shader_read.library_state(node) or {}
    if library.get("errors"):
        lines.append("%s reports: %s." % (library["path"], "; ".join(library["errors"][:2])))
    elif library.get("needs_cook"):
        lines.append("%s has not cooked since, so an error there would not show yet."
                     % library["path"])
    lines.append("The look was not checked. One Undo in Houdini reverses it.")
    return {"repaired": fixed and not new, "fault": planned["fact"],
            "repair_note": " ".join(lines)}
