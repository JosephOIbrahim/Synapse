"""Says that a model can't render when a request asks for a picture.

The panel refuses every render tool to a model (``worker_policy``). A short "render it"
never gets that far: the prompt reader answers it. A longer brief that ends in a picture
does, and a model can work through many requests before it says so (unaided test, Dec 24).
"""
import re

_ASKS = re.compile(
    r"\brender(?:ed|ing)?\s+(?:it|this|that|them|out|me|to\s+(?:disk|a\s+file)|(?:a|an|the|one|my|final|\d+)\b(?!\s+(?:settings?|setup|engine|pass(?:es)?|nodes?|flag|lop|rop|time)))"
    r"|\b(?:final|finished|rendered|beauty|hero)\s+(?:\w+\s+)?(?:render|image|picture|still|frame)\b"
    r"|\b(?:make|create|produce|give\s+me|deliver|save|export|want|need)\s+(?:me\s+)?(?:a|an|the|one)\s+(?:\w+\s+){0,2}(?:picture|still|image|render)\b(?!\s+(?:settings?|setup|pass(?:es)?|nodes?|plane|file|texture))",
    re.I)
_SAID = re.compile(r"(?:can't|cannot|can not|not able to|unable to|doesn't let|not allowed to|don't)\b[^.!?]*\brender", re.I)
_NOT = re.compile(r"\b(?:don't|do not|no need to|without|before (?:i|we|you)|not)\b[^.!?]*$", re.I)

NOTE = ("\n\nSYNAPSE doesn't let a model render, so this request can't end in a picture by itself. "
        "When the scene is ready, use **Render** below the prompt, or render from your ROP.")


def note(request: str, reply: str) -> str:
    """The line for a request that asks for a picture, or "" when the reply says it already."""
    asked = _ASKS.search(request or "")
    if not asked or _NOT.search(request[:asked.start()]) or _SAID.search((reply or "").replace("\u2019", "'")):
        return ""
    return NOTE
