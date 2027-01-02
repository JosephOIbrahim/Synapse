"""The part that the artist named goes along, and the reply says when it can't be picked out.

"Another camera on the rim of the vase", and the model sends the vase: the camera aims at its middle, and the reply says
"on the rim". So the words of the line are put back into the call for a new camera. The tool (server/handlers_place.py)
takes the prim of that part when there is one, aims at the top or the bottom for a part that is there, and else at the
whole. What it did is a line under the reply, whatever the model says about it.

Not covered: parts that can also be a place to stand ("on top of the vase", "the side of the house"), and a camera that
was there, which the model turns to the whole: that is only said.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

TOOL = "synapse_place_camera"
_PART = (r"(?P<%s>rim|lip|neck|shoulder|belly|base|foot|feet|handles?|spout|lid|cap|knob|stem|tip|roof|hood|bonnet|bumper|grille|logo|label|emblem|"
         r"wheels?|doors?|windows?|face|eyes?|nose|mouth|ears?|hands?|buttons?|blade|hilt|buckle|screen|seat)")
_OF = re.compile(r"\b(?:the |its |his |her )?" + _PART % "p" + r" (?:of|on) (?:the |a |an |this |that |our |my )?(?P<t>[\w/]+(?: [\w/]+)?)", re.I)
_HAS = re.compile(r"\b(?P<t>(?:[\w/]+ )?[\w/]+)(?:'s|\u2019s|s') " + _PART % "p" + r"\b(?! (?:light|lamp|camera|cam|key|fill))", re.I)
_NOT = re.compile(r"\b(?:not?|don'?t|do not|never|without|except|but|instead|behind|beside|next to|from|under|below|above|over|near)\b(?: \w+){0,3}? ?\Z", re.I)


#: There the camera stands or looks through: "at the foot of the bed", "by the door of the shed", "out of the window of the house".
_STANDS = re.compile(r"\b(?:by|out|out of|through|inside|outside|against|(?:camera|cam|one|it|put|place|sit|sits|sitting|stand|stands|standing|position|positioned|placed|set) (?:right |down |up )?at)\b ?\Z", re.I)
_AIMED = re.compile(r"\b(?:aim|point|look|turn|direct)\w* (?:\w+ ){0,3}at\b ?\Z", re.I)


def _fold(text: str) -> str:
    return re.sub(r"[\W_\d]+", "", str(text).rsplit("/", 1)[-1]).lower()


def part(line: Any, subject: Any) -> Optional[str]:
    """"rim" when the line names that part of the one thing that the call is about, and the call doesn't."""
    wanted = [subject] if isinstance(subject, str) else list(subject or ())
    if not isinstance(line, str) or len(line) > 400 or len(wanted) != 1:
        return None
    from synapse.panel.change_claims import _CONTEXT
    text, thing, said = _CONTEXT.sub("", line), _fold(wanted[0]), set()
    if re.fullmatch(_PART % "p", thing, re.I):          # "the rim of the wheel": a wheel is a part itself for the tool
        return None
    for got in (*_OF.finditer(text), *_HAS.finditer(text)):
        words = got["t"].split()
        front = text[:got.start() if got.re is _OF else got.end("t") - len(words[-1])]
        if thing and thing in (*map(_fold, words), _fold("_".join(words).replace("/", "_"))) and not _NOT.search(front) and (_AIMED.search(front) or not _STANDS.search(front)):
            said.add(got["p"].lower())
    return said.pop() if len(said) == 1 else None


def fit(worker, tool: str, given: Any) -> Optional[str]:
    """Puts the part into a call for a new camera. What the artist called it, or None."""
    if tool != TOOL or not isinstance(given, dict):
        return None
    named = part(worker._asked(), given.get("subject"))
    if named and not given.get("camera"):
        whole = given["subject"] if isinstance(given["subject"], str) else given["subject"][0]
        whole = str(whole).strip().rstrip("/")
        given["subject"] = ["%s/%s" % (whole, named) if whole.startswith("/") else "%s of the %s" % (named, whole)]
    return named


def say(worker, given: dict, named: Optional[str], result: dict) -> dict:
    """Keeps the line for under the reply, and tells the model when a camera that was there got the whole."""
    try:
        body = json.loads(result["content"])
    except (KeyError, TypeError, ValueError):
        return result
    if result.get("is_error") or not isinstance(body, dict):
        return result
    if named and given.get("camera"):
        whole = str((body.get("subject") or ["it"])[0])
        body["part_note"] = "the artist said \"%s\", and the camera is aimed at the whole of %s. Say so." % (named, whole)
        result = dict(result, content=json.dumps(body, sort_keys=True))
    if body.get("part_note"):
        kept = worker.__dict__.setdefault("_camera_part", [])
        kept.append(str(body["part_note"]).replace(" Say so.", ""))
    return result


def note(worker) -> str:
    """The line under the reply."""
    return "".join("\n\nAbout that camera: %s" % line for line in dict.fromkeys(getattr(worker, "_camera_part", None) or ()))
