"""The selected mesh, read with ``mesh_check`` and put in chat words. Changes nothing.

``hou`` is always passed in. Call it on Houdini's main thread.
"""
from __future__ import annotations

from . import mesh_check

#: The report's parts in reading order. "Noted" is true of many good models, so it is no warning.
HEADINGS = (("failed", "Failed"), ("unsure", "Unsure"), ("notes", "Noted"), ("passed", "Passed"),
            ("not_checked", "Not checked"))


def _category(node) -> str:
    return node.type().category().name()


def check_selected(hou) -> str:
    picked = list(hou.selectedNodes())
    if not picked:
        return "There is no mesh to check. Select one object, then ask again."
    if len(picked) > 1:
        return "Several nodes are selected. Select just one object, then ask again."
    node = picked[0]
    if _category(node) != "Sop":
        node = node.displayNode() if hasattr(node, "displayNode") else None
    if node is None or _category(node) != "Sop":
        return ("%s has no geometry I can read. Select an object under /obj, or a node inside one, then ask "
                "again." % picked[0].path())
    report = mesh_check.check_model(node, hou=hou)
    parts = ["Model check of %s, on frame %g." % (node.path(), hou.frame()), report["read"]]
    way, _, why = report["way"].partition(": ")
    if why and why not in (mesh_check.NOT_ASKED, mesh_check.MIXED):
        parts.append("The fast way to read a mesh didn't work here, so it was read one face at a time. That is "
                     "slow on a big mesh, and the result is just as good. For a bug report: %s" % why)
    if report["facts"] and not (report["failed"] or report["unsure"]):
        parts.append("Nothing looked wrong in what was checked.")
    for key, title in HEADINGS:
        if report[key]:
            parts.append("**%s**\n\n%s" % (title, "\n".join("- " + line for line in report[key])))
    parts.append("Nothing in the scene was changed.")
    return "\n\n".join(parts)
