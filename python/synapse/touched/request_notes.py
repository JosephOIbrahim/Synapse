"""The words of a request that tidying up wrote into its sticky notes, up to 5.114, found and taken out.

The note reads ``SYNAPSE · Lighting · made 3 nodes · request: ...`` and its network keeps a second copy of the
text (server/network_organise.py), which says whether anybody changed the note since. Only a note that still
reads as SYNAPSE wrote it is SYNAPSE's to change. Any other is shown, and cut only after a yes of its own. So is the
note of a light setup: its whole text was the artist's sentence, and nothing tells it from one typed since.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, List, Tuple

from ..core import undo_record
from ..server import locked_hda
from ..server.deep_hands import is_shut
from ..server.network_organise import METADATA_KEY, _NOTE_PREFIX

_log = logging.getLogger(__name__)

MARK = " · request: "
_RULE_NOTE, _RULE = "SYNAPSE_light_rule", "Set lights skip "
_LINE = re.compile(re.escape(MARK) + r"[^\n]*")


@dataclass(frozen=True)
class Note:
    network: str
    name: str
    text: str           # what the note says now, "" when the note is gone
    then: str           # what it would say

    @property
    def path(self) -> str:
        return "%s/%s" % (self.network.rstrip("/"), self.name)


@dataclass
class Found:
    ours: List[Note]                    # as SYNAPSE wrote them, or gone with their copy still there
    edited: List[Note]                  # changed since, or no telling who wrote them
    left: List[Tuple[str, str]]         # (network or note, why it can't be read or cleared)


def _cut(text: str) -> str:
    """Without the request, which SYNAPSE always wrote as the end of a line. Lines below it stay."""
    return _LINE.sub("", text)


def _copies(network: Any) -> dict:
    """The texts the network remembers, by note. Raises ValueError when that isn't readable."""
    raw = network.userData(METADATA_KEY)
    if not raw:
        return {}
    held = json.loads(raw)
    notes = held.get("notes") if isinstance(held, dict) else None
    if not isinstance(notes, dict) or not all(isinstance(text, str) for text in notes.values()):
        raise ValueError("not a list of notes")
    return notes


def look(network: Any, out: Found) -> None:
    """Add what this one network holds. Reads only."""
    path = network.path()
    try:
        copies = _copies(network)
    except (ValueError, RecursionError):
        copies = {}
        out.left.append((path, "SYNAPSE's list of its notes there can't be read. It may hold words of a request"))
    texts = {note.name(): note.text() for note in network.stickyNotes()}
    for name, text in texts.items():
        ours = copies.get(name)
        words = ours.partition(MARK)[2] if ours else ""
        if ours == text and words:
            out.ours.append(Note(path, name, text, _cut(text)))
        elif words and words in text:           # the artist wrote around them
            out.edited.append(Note(path, name, text, text.replace(MARK + words, "").replace(words, "")))
        elif MARK in text and (ours or name.startswith(_NOTE_PREFIX) or text.startswith("SYNAPSE · ")):
            out.edited.append(Note(path, name, text, _cut(text)))
        elif name.startswith(_RULE_NOTE) and text and not text.startswith(_RULE):
            out.edited.append(Note(path, name, text, _rule(network)))
    out.ours.extend(Note(path, name, "", _cut(text)) for name, text in copies.items() if name not in texts and MARK in text)
    shut = is_shut(network)
    if shut or locked_hda.is_locked_hda(network):       # the notes are part of the asset; the copies are on the node itself
        for found in (out.ours, out.edited):
            stay = [n for n in found if n.network == path and (n.text or shut)]
            out.left.extend((n.path, "it is inside a locked asset, so the words of a request in it stay") for n in stay)
            found[:] = [n for n in found if n not in stay]


def _rule(network: Any) -> str:
    """What the light setup says about itself, on its links node."""
    said = [n.comment() for n in network.children() if n.name().startswith("light_links") and n.comment().startswith(_RULE)]
    return said[0] if len(said) == 1 else _RULE + "the subject; hero lights light only the subject"


def find(hou: Any) -> Found:
    out = Found([], [], [])
    root = hou.node("/")
    for node in (root, *root.allSubChildren(True, True)):
        try:
            if node.isNetwork():
                look(node, out)
        except Exception as exc:  # noqa: BLE001 -- named, and the walk goes on
            _log.debug("request notes: %s not read", node.path(), exc_info=True)
            out.left.append((node.path(), "its sticky notes couldn't be read (%s)" % type(exc).__name__))
    return out


def forget(network: Any) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Take the words out of SYNAPSE's own notes in ``network`` and out of every copy it keeps. The caller has the
    undo group. An edited note stays, and still counts as edited. Returns the paths of what changed, and what couldn't be read."""
    found = Found([], [], [])
    look(network, found)
    if is_shut(network):
        return [], found.left
    now = {note.name(): note for note in network.stickyNotes()}
    for note in found.ours:
        if note.name in now:
            now[note.name].setText(note.then)
    try:
        copies = _copies(network)
    except (ValueError, RecursionError):
        copies = {}                             # look() has named it
    if any(MARK in text for text in copies.values()):
        held = json.loads(network.userData(METADATA_KEY))
        held["notes"] = {name: _cut(text) for name, text in copies.items()}
        network.setUserData(METADATA_KEY, json.dumps(held, sort_keys=True))
    return [note.path for note in found.ours], found.left


def cut(hou: Any, notes: List[Note]) -> Tuple[List[str], List[Tuple[str, str]]]:
    """The edited notes, after their own yes. One that reads differently by now is left alone."""
    done, left = [], []
    with undo_record.build("SYNAPSE: strip request from notes", hou.undos):
        for note in notes:
            try:
                network = hou.node(note.network)
                here = next((n for n in network.stickyNotes() if n.name() == note.name), None) if network else None
                if here is None or here.text() != note.text:
                    left.append((note.path, "it was changed after the list was made"))
                    continue
                here.setText(note.then)
                done.append(note.path)
            except Exception as exc:  # noqa: BLE001
                _log.debug("request notes: %s not cut", note.path, exc_info=True)
                left.append((note.path, "it couldn't be changed (%s)" % type(exc).__name__))
    return done, left
