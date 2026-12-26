"""A node that reads a file which isn't there is broken, also before it has cooked.

Houdini says so only once the node cooks. On Joe's PC a File node inside a network nobody looks at
had no error yet, so the scene read said "no problem found" and the reply "nothing is broken" (5.113).
Nothing is cooked or evaluated here, and a slow drive is given up on (``shader_read.Disk``).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from synapse.server import shader_read

_log = logging.getLogger(__name__)

#: Node type, and the setting with the path. Only nodes that do nothing but load it.
_READS = {"file": "file", "alembic": "fileName"}
#: The settings that say what a missing file does. Anything but an error is allowed for.
_ALLOWED = ("missingframe", "missingfile")
#: The frame, or anything else that differs from cook to cook: which file is meant can't be told.
_MOVES = re.compile(r"\$\{?(?:S?FF?\d?|T|OS|CH|N|ACTIVETAKE|WEDGE\w*)\b|[`<%@]", re.I)

SAYS = "Broken, its file isn't on disk: %s"


def fact(node: Any, disk: "shader_read.Disk", hou: Any = None) -> Optional[str]:
    """What is wrong with the file ``node`` loads, or None when nothing is or it can't be told."""
    try:
        kind = node.type()
        name = _READS.get(str(kind.name()).split("::")[0])
        if name is None or kind.category().name() != "Sop":
            return None
        if getattr(node, "isBypassed", lambda: False)() is True:
            return None
        parm = node.parm(name)
        if parm is None or shader_read._expression(parm) or not _loads(node):
            return None
        if any(str(p.rawValue()).strip().lower() not in ("error", "0") for p in map(node.parm, _ALLOWED) if p is not None):
            return None                 # "No Geometry": the artist lets it be missing
        path = str(parm.rawValue()).strip()
        if not path or _MOVES.search(path):
            return None
        if "$" in path and hou is not None:
            path = str(hou.text.expandString(path))
        return SAYS % path if disk.missing(path) else None
    except Exception as exc:  # noqa: BLE001 -- can't be told, so nothing is claimed
        _log.debug("lost_files: %s", exc)
        return None


def _loads(node: Any) -> bool:
    """A File node set to write, or to do nothing, needs no file. On Automatic one with an input may write."""
    parm = node.parm("filemode")
    if parm is None:
        return True
    mode = str(parm.rawValue()).strip().lower()
    return mode in ("read", "1") or mode in ("auto", "0") and not any(node.inputs())


__all__ = ["SAYS", "fact"]
