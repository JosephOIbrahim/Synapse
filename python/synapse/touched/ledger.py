"""This computer's log of what SYNAPSE changed: one file a scene, each line chained to the one before.

It holds the private half of every record: the node's path, the text values, the artist's request and
the model's name. SYNAPSE sends none of it anywhere. A script that somebody runs can still read the file.

Kinds of line: ``change`` (one record, with what is needed to check it and to take it back),
``step`` (SYNAPSE ran something and what it changed wasn't itemised), ``back`` (what was taken back) and
``saved`` (a fingerprint of the scene file just saved, and the records in it that sit on a copy).

What the chain shows: a line that was edited, dropped from the middle or put in later. A line that was cut
short, by a power cut say, only counts as lost. The first line has the log's own random id (``extent``). Someone who can
write this file can also write a whole new one, so it is a check, not a proof.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.file_lock import locked
from . import record

_log = logging.getLogger(__name__)
_SCENE = re.compile(r"[0-9a-f]{32}")
_lock = threading.RLock()
_read: Dict[str, "_File"] = {}
HOME: Optional[Path] = None         # tests point this at a folder of their own


_NAMES_THE_LOG = re.compile(r"synapse\W+(?:import\W+)?touched|SYNAPSE_TOUCHED_DIR", re.I)


def named_in(code: Any) -> bool:
    """Whether a script names this log. A model's script gets no further: what it reads, the model reads,
    and that can be a cloud model. A script that hides the name isn't stopped, so this is no lock."""
    return bool(_NAMES_THE_LOG.search(str(code)))


READS_THE_LOG = ("This script reads SYNAPSE's private change log, which holds the artist's own words, so it wasn't run. "
                 "Ask \"who touched this\" about a node instead.")


def folder() -> Path:
    return HOME or Path(os.environ.get("SYNAPSE_TOUCHED_DIR") or Path.home() / ".synapse" / "touched")


class _File:
    """The lines of one scene's file, read once and then only its new end."""

    def __init__(self, path: Path):
        self.path, self.lines, self.size, self.last, self.whole = path, [], 0, "start", True
        self.lost, self.spoiled = 0, False      # lines that can't be believed, and whether the last one is

    def refresh(self) -> "_File":
        try:
            size = self.path.stat().st_size
        except OSError:
            size = 0
        if size < self.size:        # replaced or cut: read it all again
            self.__init__(self.path)
        if size > self.size:
            with open(self.path, "rb") as f:
                f.seek(self.size)
                fresh = f.read(size - self.size)
            end = fresh.rfind(b"\n") + 1
            for raw in fresh[:end].splitlines():
                self._take(raw)
            self.size += end
        return self

    def _take(self, raw: bytes) -> None:
        line = _open(raw)
        body = {k: v for k, v in line.items() if k != "hash"} if isinstance(line, dict) else None
        self.spoiled = body is None or line.get("hash") != record.digest(body)
        if self.spoiled:
            self.lost += 1          # had it been a good line once, the next one's link would be broken
            return
        if line.get("before") != self.last:
            self.whole = False      # a broken link doesn't spoil the line itself
        self.last = line["hash"]
        self.lines.append(line)


def _crypto() -> Any:
    try:
        from ..core.crypto import ENCRYPTION_AVAILABLE, CryptoEngine
        return CryptoEngine.get_instance() if ENCRYPTION_AVAILABLE else None
    except Exception:  # noqa: BLE001 -- same rule as the audit log: plain text when there is no key
        _log.debug("touched: no key, so the log is plain text", exc_info=True)
        return None


def _open(raw: bytes) -> Any:
    try:
        text = raw.decode("utf-8")
        engine = None if text.startswith("{") else _crypto()
        return json.loads(engine.decrypt_line(text) if engine else text)
    except Exception:  # noqa: BLE001 -- a line that can't be opened counts as changed
        _log.debug("touched: a line of the log can't be opened")
        return None


def _of(scene: str) -> Optional[_File]:
    if not _SCENE.fullmatch(scene or ""):
        return None                 # the id came from a file somebody could have edited
    path = folder() / (scene + ".jsonl")
    held = _read.get(str(path))
    if held is None:
        held = _read[str(path)] = _File(path)
    return held.refresh()


def write(scene: str, kind: str, **body: Any) -> Dict[str, Any]:
    """Add one line. Raises when it can't be written: the caller then counts the edit as not itemised."""
    if not _SCENE.fullmatch(scene or ""):
        raise ValueError("not a scene id")
    path = folder() / (scene + ".jsonl")
    folder().mkdir(parents=True, exist_ok=True)
    # Two Houdinis can have the same scene open, and a line has to follow the other one's last.
    with _lock, locked(path, 0.25):
        file = _of(scene)
        first = {} if file.lines else {"log": record.new_id()}
        line = json.loads(json.dumps({"kind": kind, "before": file.last, **first, **body}, default=str))
        line["hash"] = record.digest(line)
        text = json.dumps(line, sort_keys=True)
        engine = _crypto()
        torn = path.exists() and path.stat().st_size > file.size       # an end without its line break
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(("\n" if torn else "") + (engine.encrypt_line(text) if engine else text) + "\n")
        file.refresh()
        return line


# -- which scene a file held --------------------------------------------------------------------------

def _place(hip: str) -> Path:
    return folder() / ("hip-%s.txt" % record.digest(os.path.normcase(hip)))


def placed(hip: str) -> tuple:
    """``(id of the scene that SYNAPSE last recorded in this scene file, how far this log was then)``, or ("", 0)."""
    try:
        scene, _, count = _place(hip).read_text(encoding="utf-8").strip().partition(" ")
        return (scene, int(count)) if _SCENE.fullmatch(scene) else ("", 0)
    except (OSError, ValueError):
        return "", 0


def place(hip: str, scene: str, count: int) -> None:
    if _SCENE.fullmatch(scene or "") and placed(hip) != (scene, count):
        _place(hip).write_text("%s %d" % (scene, count), encoding="utf-8")


MOST_READ = 256 * 1024 * 1024       # reading a bigger file whole would hold up a save


def fingerprint(hip: str) -> str:
    """Of a scene file's contents, or "" when it can't be read. Of a very big one: its size, time and both ends."""
    try:
        sha, size = hashlib.sha256(), os.stat(hip).st_size
        with open(hip, "rb") as f:
            if size > MOST_READ:
                sha.update(b"%d %d" % (size, os.stat(hip).st_mtime_ns) + f.read(1 << 20))
                f.seek(-(1 << 20), 2)
            for part in iter(lambda: f.read(1 << 20), b""):
                sha.update(part)
        return sha.hexdigest()
    except OSError:
        return ""


def lines(scene: str, kind: str = "") -> List[Dict[str, Any]]:
    with _lock:
        file = _of(scene)
        return [ln for ln in file.lines if not kind or ln.get("kind") == kind] if file else []


def whole(scene: str) -> bool:
    """Whether the scene's log is there and every line follows from the one before."""
    with _lock:
        file = _of(scene)
        return bool(file and file.lines and file.whole and not file.spoiled)


def extent(scene: str) -> tuple:
    """``(the log's own id, how many good lines it has)``."""
    with _lock:
        file = _of(scene)
        return (str(file.lines[0].get("log") or ""), len(file.lines)) if file and file.lines else ("", 0)


def lost(scene: str) -> int:
    """Lines that can't be read."""
    with _lock:
        file = _of(scene)
        return file.lost if file else 0


def check(change: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """This computer's own line for a record found on a node, or None when it has none or they differ."""
    want = record.digest(change)
    return next((ln for ln in reversed(lines(change.get("scene", ""), "change"))
                 if ln.get("id") == change.get("id") and ln.get("record") == want), None)
