"""A question that asks for two things, read whole before the model answers.

A small model read one node, answered the half it held, and offered to look up the other. So the values behind "what
would a render use" are read for it at once (server/render_uses.py), and a question with two parts says so.
"""
from __future__ import annotations

import re

SECONDS = 2.0
TWO = "The question asks for more than one thing. Look up each one before you answer, and answer them all"
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_RENDER = re.compile(r"\b(?:render(?:s|ed|er|ing)?|resolution|res|frame size|image size|samples|denois\w*|karma|xpu|exrs?|"
                     r"output (?:path|file|picture|image)|shot camera)\b", re.I)
#: Why a picture looks as it does is another reading (read_first).
_WHY = re.compile(r"\b(?:why|how come|slow\w*|noisy|noise|grain\w*|fireflies|black|dark|wrong|broken|fail\w*)\b", re.I)
_ASKED = r"(?:what|which|how|where|who|is|are|does|do|did|will|has|have|whether|if|at what|through which|with what|from which)"
_SECOND = re.compile(r"\?.*\w.*\?|(?:\band\b|\bplus\b|,|;|&)\s*(?:also\s+|then\s+)?" + _ASKED + r"\b", re.I | re.S)
_PAIR = re.compile(r"\A\W*(?:\w+\W+){0,3}?(?:what|which)\b[^,;?]*\band\s+(?:what\s+|which\s+|the\s+|its\s+|how\s+many\s+)?\w+", re.I)


def _text(request) -> str:
    return _CONTEXT.sub("", request or "").strip()


def about_a_render(request) -> bool:
    from synapse.panel.read_first import wants_a_reading
    text = _text(request)
    return bool(_RENDER.search(text)) and not _WHY.search(text) and wants_a_reading(text)


def two_parts(request) -> bool:
    from synapse.panel.read_first import wants_a_reading
    text = _text(request)
    return bool(_SECOND.search(text) or _PAIR.search(text)) and wants_a_reading(text)


def prepare(worker) -> None:
    """Before the first round: the values of the render, and that there are two things to answer."""
    from synapse.panel.history_view import with_scene_line
    from synapse.panel.named_node import _look
    from synapse.server import render_uses
    request, network = worker._asked(), getattr(worker, "_open_network", "")
    if not network:
        return
    if two_parts(request):
        worker._system = with_scene_line(worker._system, TWO)
    if about_a_render(request):         # last: a look that fails ends it here, and the model looks for itself
        said = _look(lambda hou: render_uses.line(hou, _text(request), network), SECONDS, "panel:both_halves")
        worker._system = with_scene_line(worker._system, said or "")
