"""The line the panel puts under its own answers, kept to the panel.

A panel answer goes into the chat's history with a note on where it came from. A model that reads
the note writes it under answers of its own (5.113 on Joe's PC: "Read from the open scene by the
panel, with no model call", under a wrong value). So no model is sent the note, what it has to know
rides on the artist's message instead, and the note is taken out of what a model writes.
"""
from __future__ import annotations

import re
from typing import Any, Callable

#: What the model has to know of it: the scene may have moved on.
READ_THEN = "[SYNAPSE answered this from the scene as it was then. Read the scene again before you rely on it.]"

#: In place of a reply that was the note alone.
NOTHING = "(No other words.)"

_STARTS = ("read from the open scene by the panel", "answered by the panel with no model call", "written by the panel with no model call")
_WORDS = r"(?:%s)" % "|".join(re.escape(s).replace(r"\ ", r"\s+") for s in _STARTS)
#: In brackets the whole bracket goes, with a pair inside it. Bare, only the note's own words do: what
#: a model writes after them ("..., the exposure is 0.5") is its answer.
_LINE = re.compile(r"[ \t]*(?:\n[ \t]*)*(?:\([*_]{0,3}%s(?:[^()\n]|\([^()\n]*\))*(?:\)|(?=\n)|\Z)|"
                   r"[*_]{0,3}%s(?:,? with no model call)?(?:\.(?!\d)(?: Later edits are not in it\.)?|,(?= ))?[*_]*)" % (_WORDS, _WORDS), re.I)
_LONGEST = 260


def without(text: str) -> str:
    """``text`` with no panel note in it."""
    return _LINE.sub("", text) if isinstance(text, str) and "by the panel" in " ".join(text.lower().split()) else text


def without_in(blocks: list) -> list:
    """A reply's blocks with no panel note in their text. The same list when there is none."""
    out = [dict(b, text=without(b["text"])) if isinstance(b, dict) and b.get("type") == "text" and without(b.get("text")) != b.get("text") else b for b in blocks]
    if all(new is old for new, old in zip(out, blocks)):
        return blocks
    kept = [new for new, old in zip(out, blocks) if new is old or new["text"].strip()]      # an empty text is refused by the service
    return kept or [{"type": "text", "text": NOTHING}]


class Filter:
    """Streamed words on their way to the screen. Only what could be the note's start is held back."""

    def __init__(self, emit: Callable[[str], Any]):
        self._emit, self._held = emit, ""

    def feed(self, text: str) -> None:
        self._held += text or ""
        while self._held:
            at, whole = _begins(self._held)
            if at < 0:
                break
            if not whole or not _over(self._held[at:]):
                self._pass(at)
                return
            self._held = self._held[:at] + without(self._held[at:])
            if _begins(self._held)[0] == at:        # it wasn't the note after all
                break
        self._pass(len(self._held))

    def settle(self) -> None:
        """The reply is over: what is held is the note, or words that only began like it."""
        self._held = without(self._held)
        self._pass(len(self._held))

    def _pass(self, count: int) -> None:
        said, self._held = self._held[:count], self._held[count:]
        if said:
            self._emit(said)


def _begins(text: str) -> tuple[int, bool]:
    """Where the note begins or could begin, with the space before it, and whether its first words are all there."""
    for found in re.finditer(r"(?<![^\s(*_])(?=[rawRAW(*_])", text):
        rest = " ".join(re.sub(r"^[(*_]+", "", text[found.start():]).lower().split())
        whole = any(rest.startswith(s) for s in _STARTS)
        if whole or any(s.startswith(rest) for s in _STARTS):
            return len(text[:found.start()].rstrip()), whole
    tail = len(text.rstrip())
    return (tail, False) if tail < len(text) else (-1, False)


def _over(text: str) -> bool:
    """Whether the note that ``text`` starts with has ended."""
    body = text.lstrip()
    return len(body) > _LONGEST or "\n" in body or body.startswith("(") and body.count(")") >= body.count("(")


def for_the_model(messages: list) -> list:
    """``messages`` with each panel note left out, and ``READ_THEN`` on the message it answered."""
    out = list(messages)
    for n, message in enumerate(messages):
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        said = message.get("content")
        bare = without(said) if isinstance(said, str) else without_in(said) if isinstance(said, list) else said
        if isinstance(bare, str) and bare != said and not bare.strip():
            bare = NOTHING
        if bare is said or bare == said:
            continue
        out[n] = dict(message, content=bare)
        asked = out[n - 1] if n else None
        if not isinstance(asked, dict) or asked.get("role") != "user":
            continue
        words = asked.get("content")
        if isinstance(words, str):
            out[n - 1] = dict(asked, content=words + "\n\n" + READ_THEN)
        elif isinstance(words, list):
            out[n - 1] = dict(asked, content=words + [{"type": "text", "text": READ_THEN}])
    return messages if all(new is old for new, old in zip(out, messages)) else out


__all__ = ["Filter", "READ_THEN", "for_the_model", "without", "without_in"]
