"""Marks on disk: one JSON file for each, in a folder beside the scene.

A scene gets a new file name with every version (shot_v011.hip, shot_v012.hip), so the marks belong
to the folder and each says which scene it was made in. The first line holds the head, so a list of
the marks doesn't read every look.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .mark import Look
from .same import VERSIONED, stem

logger = logging.getLogger(__name__)

FOLDER = "synapse_marks"
FORMAT, VERSION = "synapse mark", 2         # a reader takes its own alone: what is kept differs between them
NEWER = "The mark \"%s\" was made by a newer SYNAPSE, so this one can't read it."
OLDER = "The mark \"%s\" was made by an older SYNAPSE, which kept less, so this one can't compare it. Mark the look again."
BROKEN = "The mark file %s can't be read."
_WINDOWS = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)")


@dataclass(frozen=True)
class Head:
    name: str
    scene: str                              # the file's name alone
    marked: str                             # local time, ISO
    file: Path
    at: float = 0.0
    version: int = VERSION
    frame: float = 0.0
    node: str = ""
    source: str = ""
    said: Tuple[Tuple[str, str], ...] = ()  # what the render node sets over the stage


def folder(scene: str) -> Path:
    return Path(scene).parent / FOLDER


def tidy(name: str) -> str:
    return " ".join(unicodedata.normalize("NFC", name).split())


def file_name(name: str) -> str:
    """V012 and v012 are one mark, as they are one file on Windows. A name that can't be a file's
    gets a few letters that keep it apart from its likes."""
    low = tidy(name).casefold()
    safe = re.sub(r"[^a-z0-9._-]+", "_", low).strip("._ ")[:60]
    if safe != low or _WINDOWS.match(safe):
        safe = "%s-%s" % (safe or "mark", hashlib.sha1(low.encode("utf-8", "surrogatepass")).hexdigest()[:8])
    return safe + ".json"


def write(scene: str, name: str, look: Look, node="", source="", said=()) -> Head:
    """The whole file or none. An older mark of that name is replaced: the caller has asked. Raises OSError."""
    at = time.time()
    head = {"format": FORMAT, "version": VERSION, "name": tidy(name), "scene": re.split(r"[\\/]", scene)[-1], "at": at,
            "marked": datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds"),
            "frame": look.frame, "node": node, "source": source, "said": [list(s) for s in said]}
    place = folder(scene)
    place.mkdir(exist_ok=True)
    target = place / file_name(name)
    handle, temporary = tempfile.mkstemp(prefix=".writing-", suffix=".tmp", dir=place)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write('{"head": %s,\n"look": ' % json.dumps(head))
            out.write(json.dumps({"prims": look.prims, "shaders": look.shaders}, separators=(",", ":")))
            out.write("}\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            logger.debug("the unfinished mark %s stays", temporary, exc_info=True)
        raise
    return _head(head, target)


def heads(scene: str) -> Tuple[List[Head], List[str]]:
    """Every mark beside the scene, newest first, and the names of the files that can't be read."""
    found, broken = [], []
    for file in sorted(folder(scene).glob("*.json")):
        try:
            with open(file, encoding="utf-8") as text:
                first = text.readline().strip()
            found.append(_head(json.loads(first.removesuffix(",") + "}")["head"], file))
        except (OSError, ValueError, KeyError, TypeError):
            try:                                    # whole and sound, but written over by another tool
                found.append(_head(json.loads(file.read_text(encoding="utf-8"))["head"], file))
            except (OSError, ValueError, KeyError, TypeError):
                logger.warning("the mark file %s can't be read", file.name, exc_info=True)
                broken.append(file.name)
    return sorted(found, key=lambda h: (h.at, h.name), reverse=True), broken


def _head(head: Dict[str, Any], file: Path) -> Head:
    if head["format"] != FORMAT:
        raise ValueError("not a mark")
    return Head(str(head["name"]), str(head.get("scene", "")), str(head.get("marked", "")), file, float(head.get("at", 0)),
                int(head["version"]), float(head.get("frame", 0)), str(head.get("node", "")), str(head.get("source", "")),
                tuple((str(k), str(v)) for k, v in head.get("said", ())))


def named(found: List[Head], name: str) -> Optional[Head]:
    want = tidy(name).casefold()
    return next((h for h in found if h.name.casefold() == want), None)


def of_shot(found: List[Head], scene: str) -> List[Head]:
    """The marks made in this scene or in another version of it."""
    return [h for h in found if shot(h.scene) == shot(scene)]


def shot(scene: str) -> str:
    """shot_v011.hip and shot_v012_light.hip are one shot. sh010.hip and sh020.hip aren't, so only
    a version that says it is one is taken off."""
    name = stem(scene).casefold()
    return re.sub(r"[._ -]?%s(?!.*%s).*$" % (VERSIONED, VERSIONED), "", name)


def load(head: Head) -> Tuple[Optional[Look], str]:
    """``(the look, "")`` or ``(None, why)``."""
    if head.version != VERSION:
        return None, (NEWER if head.version > VERSION else OLDER) % head.name
    try:
        look = json.loads(head.file.read_text(encoding="utf-8"))["look"]
        return Look(frame=head.frame, prims=dict(look["prims"]), shaders=dict(look["shaders"]), finished=True), ""
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("the mark file %s can't be read", head.file.name, exc_info=True)
        return None, BROKEN % head.file.name
