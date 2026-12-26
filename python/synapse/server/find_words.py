"""Finding a node by an artist's words when no name holds the text itself.

Artists say "grass points"; the node is ``blade_points``. A literal search then
answers "0 match" about a node that is there. Here each word is compared with
the words a node's name and type are made of, and with the networks it sits in,
so "plum albedo" finds ``plum/skin/albedo`` before every other albedo.
Pure: strings in, a number out.
"""
from __future__ import annotations

import re
from typing import List

#: A node whose name holds the text itself, always ahead of any word match.
LITERAL = 1000
_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")
_SKIP = frozenset(
    "the and that this with from what why where which who how are was for our its has have into "
    "inside does doing any all not node nodes there here some something set".split())


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def words(text: str) -> List[str]:
    """The words of ``text`` or of a node name, lower case, without plurals."""
    out = [_stem(part.lower()) for part in _PART.findall(str(text))]
    return list(dict.fromkeys(w for w in out if w not in _SKIP and (len(w) > 2 or w.isdigit())))


def _alike(asked: str, have: str) -> bool:
    if asked == have:
        return True
    short, long = sorted((asked, have), key=len)
    return len(short) >= 4 and long.startswith(short)


def _hits(asked: List[str], have: List[str]) -> set:
    return {a for a in asked if any(_alike(a, h) for h in have)}


class Finder:
    def __init__(self, text: str):
        self.text = text
        self._needle = text.casefold()
        # "sub3/tint" and full paths: whole parts, counted from the end.
        self._tail = "/" + self._needle.strip("/") if "/" in self._needle.strip("/") else ""
        self._words = words(text)

    def score(self, name: str, kind: str, above: str = "", path: str = "") -> int:
        """0 for no match. ``above``: the path between where the search began
        and the node. It only ranks; a network's name alone makes no match."""
        if self._tail:
            if path.casefold().endswith(self._tail):
                return LITERAL
        elif self._needle in name.casefold() or self._needle in kind.casefold():
            return LITERAL
        own = _hits(self._words, words(name))
        typed = _hits(self._words, words(kind)) - own
        if not own and not typed:
            return 0
        around = _hits(self._words, words(above)) - own - typed
        return 3 * len(own) + 2 * len(typed) + 2 * len(around)
