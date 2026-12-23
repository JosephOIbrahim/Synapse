"""Does a reply say SYNAPSE rendered something, and was a render asked for?

Text only, like ``change_claims``, and built on its rules for quotes, plans,
offers and failures. ``claim_check`` decides whether a call backs the claim. On
22.0.508 a small local model answered "I rendered /stage/render_out ..." and
named a file, with no tool call and no file.

``claims_render`` returns ``"said"`` ("I rendered frame 1", "Rendered it to
a.exr", "I saved the image"), ``"state"`` ("The render is finished", which
counts only after a request to render) or None. In doubt it is None.
"""
from __future__ import annotations

import re
from typing import Optional

from synapse.panel.change_claims import (
    _ADVERB, _CONTEXT, _EARLIER, _FAILED, _HYPOTHETICAL, _NO_FAILURE, _OPEN, _POLITE, _YES, _plain)

# Not the adjective: "and rendered images look the same".
_RENDERED = r"(?:re-?)?rendered\b(?!\s+(?:images?|outputs?|results?|files?|frames?(?!\s+\d))\b)"
_PICTURE = r"(?:(?!to\b|in\b|for\b)[\w./-]+\s+){0,3}?(?:render|image|frame|picture|exr)\b(?!\s+(?:settings?|node|path|size|range|camera)\b)"
_DID = (r"(?:" + _RENDERED
        + r"|(?:saved|wrote|written|exported)\s+(?:the|your|a|this)\s+" + _PICTURE
        + r"|(?:finished|completed|ran|run|done)\s+(?:the|your|a|this)\s+(?:[\w-]+\s+){0,2}?render\b"
          r"(?!\s+(?:settings?|node|setup|check)\b))")
_FIRST = re.compile(r"\b(?:I|we)(?:'ve| have)?\s+(?:[^,;:]{1,80}?,?\s+and\s+)?" + _ADVERB + _DID, re.I)
_BARE = re.compile(_OPEN + r"(?:re-?)?rendered\s+(?:the\b|it\b|your\b|this\b|frames?\s+\d|/|to\b|at\b)", re.I)
_STATE = re.compile(
    r"\b(?:render(?:ing)?(?:\s+(?:of|for|at)\s+\S+)?|frames?\s+[\d-]+|(?:the|your)\s+(?:image|frame|picture|exr))"
    r"\s+(?:(?:is|are|was|were|has|have)\s+)?(?:(?:now|been|successfully|all)\s+)*"
    r"(?:(?:re-?)?rendered|finished|completed?|done|saved|written|exported|ready)\b", re.I)
_AFTER = re.compile(r"\b(?:after|before|as soon as|last|existing|you)\b", re.I)
_NOT = re.compile(r"\b(?:no|not|nothing|never|without|yet)\b|n't\b", re.I)

_ASKS = re.compile(
    r"^\W*" + _POLITE + r"(?:(?:re-?)?render\b(?!\s+(?:settings?|node|engine|time)\b)"
    r"|(?:do|run|start|launch|make|give\s+me|save|get|kick\s+off)\b.*\brender\b(?!\s+(?:settings?|node|setup)\b))", re.I)


def asks_for_render(request: str, last_reply: str = "") -> bool:
    """The artist asked for a render now. "How do I render?" does not."""
    text = _CONTEXT.sub("", (request or "").replace("\u2019", "'")).strip()
    if _YES.match(text):
        return bool(re.search(r"\brender\b", last_reply or "", re.I))
    return any(_ASKS.match(part) for part in re.split(r"[.!?;,\n]\s+|\b(?:and|then)\b", text))


def claims_render(reply: str) -> Optional[str]:
    text = _plain(reply or "")
    text = _NO_FAILURE.sub("", text)
    if _FAILED.search(text):
        return None         # it says something did not work: the artist is told
    found = None
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        sentence = sentence.strip()
        said = _FIRST.search(sentence) or _BARE.match(sentence)
        claim = said or _STATE.search(sentence)
        if (claim is None or sentence.endswith("?") or _NOT.search(sentence)
                or _EARLIER.search(sentence) or _AFTER.search(sentence[:claim.end()])
                or _HYPOTHETICAL.search(sentence[:claim.end()])):
            continue
        if said:
            return "said"
        found = "state"
    return found
