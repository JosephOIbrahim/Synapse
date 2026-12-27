"""Whether the artist asks for a number that only cooked geometry holds."""
from __future__ import annotations

import re

_COUNT = re.compile(
    r"\b(?:how\s+(?:many|much)|count|number\s+of|total|amount\s+of)\b.*\b(?:points?|pts?|poly(?:gon)?s?|prim(?:itive)?s?|"
    r"faces?|quads?|tris?|triangles?|vert(?:ex|ices|s)?|voxels?|pieces?|copies|instances|packed|curves?|strands?|hairs?|"
    r"geo(?:metry)?|mesh(?:es)?)\b"
    r"|\b(?:point|prim(?:itive)?|poly(?:gon)?|face|vertex|vert|voxel|piece|tri(?:angle)?)[\s-]*counts?\b", re.I | re.S)
_SIZE = re.compile(
    r"\bhow\s+(?:big|tall|wide|high|long(?! (?:do|does|did|will|would|has|have|until|to|is it going)\b)|deep|large|dense|thick)\b"
    r"|\b(?:what(?:['\u2019]?s|\s+is|\s+are)?|give\s+me|tell\s+me|get|measure|check)\b[^.?!]*\b(?:size|dimensions?|bounds|bounding\s+box|"
    r"bbox|height|width|(?<!focal )length|depth(?! of field)|extents?|cent(?:er|re|roid))\b", re.I)
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")


def asks(request) -> bool:
    text = _CONTEXT.sub("", request or "")
    return bool(_COUNT.search(text) or _SIZE.search(text))
