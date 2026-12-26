"""The selected groom, read with ``groom_check`` and put in chat words. Changes nothing.

``hou`` is always passed in. Call it on Houdini's main thread.
"""
from __future__ import annotations

from typing import Any, Optional, Tuple

from . import groom_check

#: Houdini took 52 s to read 100,000 hairs, so a bigger groom is read every k-th hair.
HAIRS_READ = 20000
#: Longest walk over the hairs, and again over the skin; it stops there and says so. Cooks come on
#: top and can't be cut short. Reading 20,000 of 120,000 hairs took 2.5 s in all in 22.0.508.
SECONDS = 10.0

_HEADINGS = (("failed", "Failed"), ("unsure", "Unsure"), ("passed", "Passed"), ("not_checked", "Not checked"))


def _built_fur(hou, node) -> Optional[Tuple[Any, Any, Any]]:
    """``(hair, skin_now, CONTROLS)`` when ``node`` is fur this package built and still wired
    as built: the object, or its FUR, follow_mesh or CONTROLS node. ``hair`` is FUR, or a node the
    artist added after it when that is picked or displayed. Otherwise None."""
    sop = node.type().category().name() == "Sop"
    home = node.parent().path() if sop else node.path()
    fur, follow, live, controls = (hou.node("%s/%s" % (home, name))
                                   for name in ("FUR", "follow_mesh", "skin_now", "CONTROLS"))
    if fur is None or follow is None or live is None or controls is None:
        return None
    inputs = follow.inputs()
    if len(inputs) < 3 or inputs[2] is None or inputs[2].path() != live.path():
        return None
    if [n.path() for n in fur.inputs()] != [follow.path()]:
        return None
    if not sop:
        hair = node.displayNode()
    else:
        hair = fur if node.path() in (follow.path(), controls.path()) else node
    if hair is None or not _comes_from(hair, fur.path()):
        return None
    return hair, live, controls


def _comes_from(node, path: str) -> bool:
    """Is ``path`` this node, or anywhere above it in the same network?"""
    todo, seen = [node], set()
    while todo:
        at = todo.pop()
        if at is None or at.path() in seen:
            continue
        if at.path() == path:
            return True
        seen.add(at.path())
        todo.extend(at.inputs())
    return False


def _frames(frames) -> str:
    said = ["%g" % f for f in frames]
    return "frame " + said[0] if len(said) == 1 else "frames %s and %s" % (", ".join(said[:-1]), said[-1])


def check_selected(hou) -> str:
    picked = list(hou.selectedNodes())
    if not picked:
        return "There is no groom to check. Select one groom, then ask again."
    if len(picked) > 1:
        return "Several nodes are selected. Select just one groom, then ask again."
    node, skin, frames, controls = picked[0], None, None, None
    built = _built_fur(hou, node)
    if built:
        node, skin, controls = built
        frames = sorted({float(controls.parm("restframe").eval()), float(hou.frame())})
    rep = groom_check.read_houdini(hou, node, skin, frames=frames,
                                   max_curves=HAIRS_READ, budget_s=SECONDS)
    facts = rep["facts"]
    head = "Groom check of %s" % node.path()
    if skin is not None and "root_distance" in facts:
        head += ", against its live mesh %s" % skin.path()
    if facts.get("frames"):
        head += ", on %s" % _frames(facts["frames"])
    read, total = facts.get("curves_read", 0), facts.get("curves", 0)
    if not read:
        amount = "No hair was read."
        if controls is None:
            amount += " To check fur SYNAPSE built, select its fur object, not the mesh it grows on."
    elif read < total:
        amount = "Read %s of %s hairs. The rest weren't checked." % (format(read, ","), format(total, ","))
    else:
        amount = "Read all %s hairs." % format(read, ",")
    parts = [head + ".", amount]
    if skin is not None and "root_distance" not in facts:
        parts.append("The hair was not compared with its live mesh.")
    if controls is not None:
        rep["unsure"] = [line for line in rep["unsure"] if line != groom_check.NO_ORIENT]
    if controls is not None and controls.parm("preview").eval() < 1:
        parts.append("Preview Fraction on CONTROLS is %g, so these are the thinned viewport hairs, "
                     "not the full count you would render." % controls.parm("preview").eval())
    for key, title in _HEADINGS:
        if rep[key]:
            parts.append("**%s**\n\n%s" % (title, "\n".join("- " + line for line in rep[key])))
    parts.append("Nothing in the scene was changed.")
    return "\n\n".join(parts)
