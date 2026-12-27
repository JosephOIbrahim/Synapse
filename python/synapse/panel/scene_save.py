"""Saving the scene file because the artist asked.

``plan`` works out the one file and names it in the question. ``do`` writes that file and no other: when the
scene or the file changed since the question, it writes nothing. Main thread only; ``hou`` is passed in.
Nothing here is a tool of the model's.
"""
from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

NO_SCENE = "There is no open scene to save."
NEEDS_NAME = "name"
MOVED = "Another scene is open than when I asked, so nothing was saved. Ask again."
CHANGED = "%s changed on disk since I asked, so nothing was saved. Look at that file, then ask again."
APPEARED = "%s wasn't there when I asked, and now it is. Nothing was saved. Ask again."
NO_FOLDER = "There is no folder %s, so nothing was saved. Make it first, or pick another one."
_VERSION = re.compile(r"(?<![a-z])v(\d+)(?![a-z0-9])", re.I)
_ENDING = re.compile(r"\.hip(?:lc|nc)?\Z", re.I)


def _stamp(path: str) -> Optional[Tuple[int, int]]:
    """What the file on disk looks like now. None when it isn't there."""
    try:
        found = os.stat(path)
    except FileNotFoundError:
        return None
    return found.st_mtime_ns, found.st_size


def _shown(path: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in path.replace("\\", "/")).split())[:400]


def _ending(hou: Any, path: str, unnamed: bool) -> str:
    """The ending Houdini will write. A limited licence decides it; otherwise the open file keeps its own."""
    licence = str(hou.licenseCategory()).lower()
    if "apprentice" in licence or "education" in licence:
        return ".hipnc"
    has = _ENDING.search(path)
    if "indie" in licence:
        return ".hipnc" if has and not unnamed and has.group().lower() == ".hipnc" else ".hiplc"
    return has.group() if has and not unnamed else ".hip"


def _numbered(stem: str, number: Optional[int], folder: str) -> str:
    """``stem`` with this version number, or with the one after the highest in the folder. A scene without a
    number counts as version 1."""
    at = list(_VERSION.finditer(stem))
    before, after, now, width = (stem[:at[-1].start(1)], stem[at[-1].end(1):], int(at[-1][1]), len(at[-1][1])) if at else (stem + "_v", "", 1, 3)
    if number is None:
        same = re.compile(re.escape(before) + r"(\d+)" + re.escape(after) + r"\.hip(?:lc|nc)?", re.I)
        number = max([now, *(int(hit[1]) for hit in map(same.fullmatch, os.listdir(folder)) if hit)]) + 1
    return "%s%0*d%s" % (before, width, number, after)


def _root(hou: Any, name: str) -> str:
    """"$HIP/", "$JOB/" and "~/" as folders. Nothing else in a name is worked out."""
    var = re.match(r"\$(hip|job|home)(?=/)|~(?=/)", name, re.I)
    if not var:
        return name
    return (hou.getenv((var[1] or "HOME").upper()) or os.path.expanduser("~")).replace("\\", "/").rstrip("/") + name[var.end():]


def _same(one: str, other: str) -> bool:
    return os.path.normcase(os.path.normpath(one)) == os.path.normcase(os.path.normpath(other))


def plan(values: Dict[str, Any], hou: Any) -> Tuple[str, Dict[str, Any], str]:
    """``(what the question says, the values to keep with it, why there is nothing to ask)``. ``itself`` among the
    values: it is the open file, there on disk, that is written again."""
    if hou is None:
        return "", {}, NO_SCENE
    path, unnamed, how = hou.hipFile.path().replace("\\", "/"), bool(hou.hipFile.isNewFile()), values["how"]
    if unnamed and how != "as":
        return "", {}, NEEDS_NAME
    folder, _slash, own = path.rpartition("/")
    ending, stem = _ending(hou, path, unnamed), _ENDING.sub("", own)
    if how == "as":
        name = _root(hou, values["name"])
        there, _slash, last = name.rpartition("/")
        if there and not re.match(r"[a-z]:|/", there + "/", re.I):
            there = "%s/%s" % (folder, there)
        folder, stem = there or ("/" if _slash else folder), last
    folder = folder + "/" if re.fullmatch(r"[a-z]:", folder, re.I) else folder or "/"
    if not os.path.isdir(folder):
        return "", {}, NO_FOLDER % _shown(folder)
    if how in ("next", "number"):
        stem = _numbered(stem, int(values["name"]) if how == "number" else None, folder)
    target = "%s/%s%s" % (folder.rstrip("/"), stem, ending)
    if os.path.isdir(target):
        return "", {}, "%s is a folder, so nothing was saved." % _shown(target)
    before, itself = _stamp(target), not unnamed and _same(target, path)
    keep = "" if unnamed or itself else "\n%s stays as it was last saved, and you go on in the new file." % _shown(own)
    if itself:
        says = "Save the scene over %s?" % _shown(target) if before else "%s is not on disk any more. Save the scene there again?" % _shown(target)
    elif before:
        says = "%s is there already, last changed %s. Write this scene over it? What that file holds now is lost.%s" % (
            _shown(target), time.strftime("%d %b %Y, %H:%M", time.localtime(before[0] / 1e9)), keep.replace("the new file", "that file"))
    else:
        says = "Save the scene as a new file, %s?%s" % (_shown(target), keep)
    return says, {"how": how, **({"name": values["name"]} if "name" in values else {}), "scene": hou.hipFile.path(), "target": target,
                  "before": before, "itself": bool(itself and before)}, ""


def do(values: Dict[str, Any], hou: Any) -> str:
    if hou is None:
        return NO_SCENE
    target, before = values["target"], values["before"]
    if hou.hipFile.path() != values["scene"]:
        return MOVED
    if _stamp(target) != before:
        return (CHANGED if before else APPEARED) % _shown(target)
    try:
        if values["itself"]:
            hou.hipFile.save()
        else:
            hou.hipFile.save(file_name=target)
    except Exception as exc:  # noqa: BLE001 -- a full disk or a locked file: the artist has to hear it
        logger.warning("the scene was not saved", exc_info=True)
        return "The scene was not saved to %s. Houdini says: %s" % (_shown(target), _shown(str(exc)) or type(exc).__name__)
    written = hou.hipFile.path()
    now = _stamp(written)
    if now is None or _same(written, target) and now == before:
        return "Houdini gave no error, but I can't see a new file at %s. Check it before you go on." % _shown(written)
    return "Saved %s." % _shown(written)
