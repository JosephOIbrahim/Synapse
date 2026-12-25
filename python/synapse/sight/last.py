"""What the last look found, for the next prompt and for "what changed in the picture?".

Text only: no picture leaves here for a model. One look is kept, viewport or
render, whichever ended later, for as long as Houdini is open.
"""
from __future__ import annotations

import threading
import time

from .contract import CHANGED, UNCHANGED, SightNote

LEAD = "SYNAPSE measured this in the picture after its last change (%s): "
LIMIT = 240
NOTHING = "SYNAPSE has not compared any pictures yet in this session."

_lock = threading.Lock()
_note: SightNote | None = None
_at = 0.0


def remember(note: SightNote | None) -> None:
    """Keep ``note``. None means the scene may have changed with no look at it, so
    what was seen before is no longer about the last change."""
    global _note, _at
    with _lock:
        _note, _at = note, time.time()


def last_note() -> dict:
    """``says`` (plain words), ``status``, ``lines`` and ``picture``, a path on this PC or ""."""
    with _lock:
        note = _note
    if note is None:
        return {"says": NOTHING, "status": "", "lines": [], "picture": ""}
    return {"says": " ".join(note.lines), "status": note.status, "lines": list(note.lines), "picture": note.picture}


def context_line() -> str:
    """One line to put with the artist's next prompt, so "too bright, halfway back" has
    something to refer to. "" when the last look measured nothing.

    It can hold scene names, like any other scene text a model is given."""
    with _lock:
        note, at = _note, _at
    if note is None or note.status not in (CHANGED, UNCHANGED) or not note.lines:
        return ""
    text = LEAD % time.strftime("%I:%M %p", time.localtime(at)).lstrip("0")
    measured = [line for line in note.lines if line not in note.closing]    # a change, not one picture
    for line in measured:                   # whole lines only, largest area first
        if len(text) + len(line) + 1 > LIMIT and not text.endswith(": "):
            break
        text += ("" if text.endswith(": ") else " ") + line
    return text if len(text) <= LIMIT else text[:LIMIT - 1] + "…"
