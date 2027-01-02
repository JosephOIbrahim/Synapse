"""A line that asks for a new camera doesn't change the one that was there.

"Another camera on the vase, low angle", and the model calls synapse_place_camera with ``camera: shot_cam``: the tool
would turn the approved camera. The same call without ``camera`` is what was asked, so that is what is sent. In doubt
the call goes as the model wrote it: a held line must never be one that wanted the old camera changed.

Not covered: several cameras in one line, a line that also changes the old camera, a next line such as "one more",
and a model that writes on the old camera's settings itself.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

from synapse.panel.exposure_hold import plain_text
from synapse.panel.lens_hold import _STAY, _new

TOOL = "synapse_place_camera"
REASON = "a_new_camera_was_asked"
_LONGEST = 400

_MAKE = r"(?:add|make|build|create|put|place|drop|insert|stick|set up|give me|give us|need|want|get me|i'd like|we'd like|let's have|can i have|can i get|could i get)(?: me| us| in| down)?"
_KIND = r"(?:(?:low|high|wide|tight|static|locked|hero|top|side|front|close|angle|up|long|lens|render|shot|extra|new|\d+ ?mm|second|third|separate|different)[ -]?){0,3}"
_CAMERA = r"(?:camera|cam)\b"
#: What may follow the camera. "A new camera move", "a new camera angle" and "a camera lower" are about the old one.
_THEN = (r"(?=\s*(?:\Z|[.,;:!?)]|(?:on|for|at|from|with|without|that|which|looking|showing|framing|facing|aimed|pointed|pointing|aiming|to|in|behind|beside|"
         r"next|above|over|under|below|near|opposite|called|named|and|but|so|please|low|high|close|wide|left|right)\b))")
_PARTS = {"k": _KIND, "c": _CAMERA, "t": _THEN, "m": _MAKE}
_ASKS = re.compile(
    r"\b(?:another|an? (?:\w+ )?(?:new|second|third|fourth|extra|additional|separate|different|fresh)|one more|an? extra) %(k)s%(c)s%(t)s"
    r"|(?:\A|[.!;,] ?)(?:and |now |then |ok |okay |please )*(?:add |make |create |build )?new %(k)s%(c)s(?=\s*(?:\Z|[.,;:!]|(?:on|for|looking|called|named|with|from|behind|framing|showing)\b))" % _PARTS)
#: "Put a camera on the vase" says neither new nor another, so it is taken only when nothing in the line points at the old one.
_A_CAMERA = re.compile(r"\b%(m)s an? %(k)s%(c)s%(t)s" % _PARTS)
_THAN_BEFORE = re.compile(r"\b(?:closer|nearer|lower|higher|wider|tighter|further|farther|longer|shorter|back|again|still|more|less|instead|wrong|(?:it|camera|cam)(?:'s| is))\b")
_NOT = re.compile(r"\b(?:no|not|don't|dont|do not|never|without|instead of|rather than|didn't|doesn't)\b(?: \w+){0,4}? (?:camera|cam)s?\b"
                  r"|\b(?:one (?:camera|cam) only|only (?:one|a single|the)|just the one|single (?:camera|cam))\b"
                  r"|\b(?:i mean|i meant|no,? wait|wait|actually|scratch that|never ?mind|sorry|rather)\b")       # the line corrects itself
#: The camera that is there, and a word that changes something: the line may want both.
_THERE = re.compile(
    r"/[\w/]*\w|\b\w+_cam\w*\b|\bcam(?:era)?_\w+|\bcam(?:era)?\d+\b"
    r"|\b(?:the|my|our|this|that|your|its|existing|current|old|main|other|first|same) (?:[\w-]+ ){0,2}(?:camera|cam|one|shot|view|framing)\b"
    r"|\b(?:ours|mine|same (?:camera|cam)|what(?:'s| is) there|what (?:we|i) have)\b"
    r"|\b(?:camera|cam) (?:one|two|a|b|1|2|i have|we have)\b|\bexisting\b|\b(?:this|that) one\b")
_CHANGES = re.compile(
    r"\b(?:mov(?:e|ing)|turn(?:ing)?|point(?! of)|aim|rotat\w+|pan|tilt|push|pull|rais(?:e|ing)|lower(?:ing)?|bring|dolly|crane|orbit|zoom|re-?fram\w+|set(?! up)|chang\w+|"
    r"adjust\w*|tweak\w*|swing|swap\w*|replac\w+|use|updat\w+|fix|convert|into|re-?position\w*|shift|slide|look|back up|go|edit|modify|re-?us\w+|overwrit\w+|overrid\w+|start over|redo|reset|same (?:camera|cam)|widen|tighten|"
    r"make (?:the|my|this|that|it|\w+_cam\w*)|or)\b")
_NAMED = re.compile(r"\b(?:named|called|name it|call it)(?: as)? [`'\"]?[\w.-]+[`'\"]?")
_CALLED = re.compile(r"\b(?:named|called|name it|call it)(?: as)? [`'\"]?([A-Za-z_]\w*)", re.I)


def asks_for_a_new_camera(line: Any) -> bool:
    if not isinstance(line, str) or not 0 < len(line) <= _LONGEST:
        return False
    from synapse.panel.change_claims import _CONTEXT
    text = re.sub(r"\s+", " ", _NAMED.sub("named x", plain_text(_CONTEXT.sub("", line)))).strip()
    rest = _STAY.sub(" ", text)                          # "don't touch shot_cam" wants it held too
    if _NOT.search(rest):
        return False
    if _ASKS.search(text):
        return not (_THERE.search(rest) and _CHANGES.search(rest))
    return bool(_A_CAMERA.search(text)) and not (_THERE.search(rest) or _THAN_BEFORE.search(rest))


def _made_one(worker) -> bool:
    made = getattr(worker, "_made", None)
    return callable(made) and any("cam" in str(path).rsplit("/", 1)[-1].lower() for path in made() or ())


def fit(worker, tool: str, given: Any) -> Tuple[Any, Optional[str]]:
    """``(what may be sent, the camera that stays)``. None to send: this request has its new camera already.
    ``(given, None)``: the call goes as it is."""
    if tool != TOOL or not isinstance(given, dict) or not given.get("camera") or getattr(worker, "_only_asked", False) is True:
        return given, None
    if _new(worker, given) or not asks_for_a_new_camera(worker._asked()):
        return given, None
    if _made_one(worker):
        return None, str(given["camera"])
    sent = {k: v for k, v in given.items() if k != "camera"}
    name = _CALLED.search(worker._asked())
    if name and not given.get("name") and name.group(1).lower() == str(given["camera"]).rsplit("/", 1)[-1].lower():
        sent["name"] = name.group(1)                     # "a new camera called cam_low", and the model put the name there
    return sent, str(given["camera"])


def refused(camera: str) -> dict:
    return {"error": "Not done. The artist asked for a new camera, and it is made. %s stays as it was. Don't change it another way." % camera,
            "outcome": "refused", "dispatched": "no", "reason": REASON}


def say_kept(result: dict, camera: str) -> dict:
    """The call's answer, with what was made of it."""
    try:
        body = json.loads(result["content"])
    except (KeyError, TypeError, ValueError):
        return result
    if result.get("is_error") or not isinstance(body, dict):
        return result
    body["kept"] = "The artist asked for a new camera, so a new one was made and %s wasn't changed. Say so in your reply." % camera
    return dict(result, content=json.dumps(body, sort_keys=True))
