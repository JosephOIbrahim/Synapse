"""A question that asks for two things, read whole before the model answers.

A small model read one node, answered the half it held, and offered to look up the other. So the values behind "what
would a render use" are read for it at once (server/render_uses.py), and a question with two parts says so.
"""
from __future__ import annotations

import re
from difflib import get_close_matches

SECONDS = 2.0
HELD = "The question asks for more than one thing. The line below was just read from the scene. Look up what it leaves out, and answer every part"
TWO = "The question asks for more than one thing. Look up each one before you answer, and answer them all"
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_RENDER = re.compile(r"\b(?:render(?:s|ed|er|ing)?|resolution|res|frame size|image size|samples|denois\w*|karma|xpu|exrs?|"
                     r"output (?:path|file|picture|image)|shot camera)\b", re.I)
#: Why a picture looks as it does is another reading (read_first).
_WHY = re.compile(r"\b(?:why|how come|slow\w*|noisy|noise|grain\w*|fireflies|black|dark|wrong|broken|fail\w*|difference|mean(?:s|ing)?|(?:do|does) [\w ]{1,30} (?:actually |really )?do)\b", re.I)
#: "Farm sheet: camera, res, samples pls" asks without a question word, so a line that names two things a render uses
#: and asks for no change is taken. The values are only read out: at worst they tell something nobody asked.
_SURE = {"camera": "camera camra cam cams cameras", "size": "resolution resoluton res rez 1080p 4k uhd", "samples": "samples sampling spp",
         "engine": "engine cpu xpu renderer", "frames": "framerange range", "picture": "picture exr exrs image", "denoiser": "denoiser denoise",
         "blur": "blur mblur"}
#: These say little alone: "how large", "what path".
_MAYBE = {"size": "size sizes large larger big bigger wide tall dimensions pic", "frames": "frames frame", "picture": "output path folder filename file files",
          "lights": "lights light lamps", "engine": "karma", "render": "render renders rendering rop farm"}
_WORDS = [({w: key for key, words in table.items() for w in words.split()}) for table in (_SURE, _MAYBE)]
#: "Camera and samples pls" is no order.
_PLEASE = re.compile(r"\b(?:please|pls|plz)\b", re.I)
#: "Frame range" and "render settings" name a value; read_first takes their first word for an order.
_NOUN = re.compile(r"\b(?:frame|light|render) (?=r\w{3}e\b|counts?\b|settings?\b|sizes?\b|path\b)", re.I)
#: "Need the camera and the range" and "give me both" ask too, and "maybe set" is an order.
_LEAD = re.compile(r"\A\W*(?:(?:(?:can|could|would) you (?:please )?(?:list|summari[sz]e|sum up|read out|give me|tell me)|hey|hi|ok|so|and|maybe|perhaps|quick one|(?:i|we)\s+(?:just\s+)?(?:need|want)|need|want|give me|gimme|get me|"
                   r"remind me|tell me|show me|list|to know|the)\b\W*)+", re.I)
_ASKED = r"(?:what|which|how|where|who|is|are|does|do|did|will|has|have|whether|if|at what|through which|with what|from which)"
_SECOND = re.compile(r"\?.*\w.*\?|(?:\band\b|\bplus\b|,|;|&)\s*(?:also\s+|then\s+)?" + _ASKED + r"\b", re.I | re.S)
_PAIR = re.compile(r"\A\W*(?:\w+\W+){0,3}?(?:what|which)\b[^,;?]*\band\s+(?:what\s+|which\s+|the\s+|its\s+|how\s+many\s+)?\w+", re.I)


def _text(request) -> str:
    return _CONTEXT.sub("", request or "").strip()


def _named_values(text):
    """(what the line surely asks about, what it may ask about), typos included."""
    found = [set(), set()]
    for word in set(re.findall(r"[a-z]{3,}|1080p|4k", text.lower())):
        for table, into in zip(_WORDS, found):
            near = [word] if word in table else get_close_matches(word, table, 1, .8) if len(word) > 4 else []
            if near:
                into.add(table[near[0]])
                break
    return found


def about_a_render(request) -> bool:
    from synapse.panel.read_first import _ORDERS, _STARTS, wants_a_reading
    text = _text(request)
    bare = _LEAD.sub("", _PLEASE.sub(" ", _NOUN.sub("", text)))
    if "?" not in text and re.search(r"(?<![\w/.])\d{2,}(?!p\b)", text):
        return False                    # "96 samples and XPU for this one" names what to set
    if not bare or _WHY.search(text) or _STARTS.match(bare) or _ORDERS.search(bare):
        return False
    if _RENDER.search(text) and wants_a_reading(text):
        return True
    sure, maybe = _named_values(text)
    return bool(sure) and len(sure | maybe) > 1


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
    said, two = "", two_parts(request)
    if about_a_render(request):
        said = _look(lambda hou: render_uses.line(hou, _text(request), network), SECONDS, "panel:both_halves") or ""
    if two:
        worker._system = with_scene_line(worker._system, HELD if said else TWO)
    if said:
        worker._system = with_scene_line(worker._system, said)
