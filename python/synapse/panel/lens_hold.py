"""A line that asks for a camera's lens and nothing else doesn't move, turn or crop a camera that was there.

"Go to 70mm on shot_cam", and the model sends ``{focalLength: 70, tz: 5}``: the artist gets the lens, and the camera
stays where the framing was approved. The line has to be known word by word. In doubt nothing is held, and the
line goes on to camera_stays, which reads every other line.

Not covered: Python, a transform node, a move of the camera's parent or rig, and a next line such as "a bit longer".
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

from synapse.panel import camera_stays
from synapse.panel.exposure_hold import _on_a_new_node, plain_text

REASON = "only_the_lens_was_asked"
_LONGEST = 300

_CAM = r"(?:/[\w/]*)?\w*cam(?:era)?s?\w*"
_NUM = r"\d+(?:\.\d+)?"
_A = r"(?:the |my |our |this |that )?"
_STAYS = r"(?:put|there|still|where (?:it|she|he)(?: is|'s)(?: now)?|as (?:it )?is|as it's|locked|alone|the same)"
#: That the camera stays, as whole phrases: a loose "don't" or "it" would let odd lines through.
_STAY = re.compile(
    r"(?:\b(?:and|but|just) )?(?:"
    r"\b(?:don't|dont|do not|never|without|not|no) (?:move|moving|touch|touching|shift|shifting|turn|turning|reframe|reframing) (?:%(a)s%(cam)s|it|(?:the )?(?:position|framing|angle))(?: (?:itself|though|please))?"
    r"|\b(?:keep|keeping|leave|leaving) (?:%(a)s%(cam)s|it|(?:the )?position) %(stays)s"
    r"|%(a)s%(cam)s (?:itself )?(?:stays|should stay|must stay|has to stay) %(stays)s"
    r"|\b(?:at |from |in )?(?:the )?same (?:spot|position|place)"
    r"|\b(?:the )?lens (?:only|alone)|\b(?:change |touch )?nothing else|\bleave (?:everything|all) else(?: %(stays)s)?|\b(?:only|just) the lens"
    r")(?=\s*(?:$|[,.;!]|\band\b|\bbut\b|\bplease\b))" % {"a": _A, "cam": _CAM, "stays": _STAYS})
_POLITE = re.compile(r"\b(?:(?:can|could|would|will) (?:you|we|i)(?: please)?|(?:i|we)(?:'d| would) like(?: to)?|(?:i|we) (?:want|need)(?: to)?|let's|lets|go ahead and|please|pls|plz|thanks|thank you|thx)\b")
_LENS = r"(?:lens|focal length|focal|glass)"
_MM = r"(?:mm|mil|mill|millimet(?:er|re)s?)"
_NAMES_IT = re.compile(r"\b(?:lens|focal(?: length)?)\b|\d ?-?%s\b" % _MM)
_WORDS = frozenset((
    "lens focal length glass mm mil mill millimeter millimetre millimeters millimetres "
    "set change switch swap go use try put give make bring take get shoot pop throw "
    "to at on for of with from instead now then the a an my our this that it its it's is as "
    "longer shorter wider wide long short prime telephoto shot main hero ok okay hey hi so also , . ! : ; =").split())


def asks_only_for_the_lens(line: Any) -> bool:
    if not isinstance(line, str) or not 0 < len(line) <= _LONGEST:
        return False
    from synapse.panel.change_claims import _CONTEXT
    text = plain_text(_CONTEXT.sub("", line))
    bare = _POLITE.sub(" ", text)
    if "?" in text and bare == text:
        return False                                    # a question has its own guard (read_first)
    rest = _STAY.sub(" ", bare.replace("?", " "))
    # "Wide shot, 35mm" names a framing, which can take a move.
    if not _NAMES_IT.search(bare) or re.search(r"\b(?:wide|long|close|short)(?:r|er)? (?:shot|%s)\b" % _CAM, rest):
        return False
    rest = re.sub(r"\bfrom (?:a |the )?%s ?-?%s? (?=to\b)" % (_NUM, _MM), " ", rest)       # "from 50 to 70mm"
    rest = re.sub(r"(\d) ?-?(%s)\b" % _MM, r"\1 \2", rest)
    words = re.findall(r"/[\w/]+|%s(?![\w.]*\w)|[^\W\d][\w']*|\S" % _NUM, rest)
    numbers = [w for w in words if re.fullmatch(_NUM, w)]
    if len(numbers) > 1 or not numbers and not {"longer", "shorter", "wider", "wide", "long", "telephoto"} & set(words):
        return False
    return all(w in _WORDS or w in numbers or re.fullmatch(_CAM, w) for w in words)


#: By exact name: "shutter" and "projection" begin with the same letters. Crop and film back change the picture too.
_PLACES = frozenset((
    "t tx ty tz r rx ry rz s sx sy sz scale p px py pz pr prx pry prz xord rord keeppos xform "
    "translate translatex translatey translatez rotate rotatex rotatey rotatez pivot "
    "lookat lookatenable lookatpath lookatprim lookatposition lookatpositionx lookatpositiony lookatpositionz lookup constraintson constraintspath "
    "aperture horizontalaperture verticalaperture horizontalapertureoffset verticalapertureoffset aspectratio "
    "win winx winy winsize winsizex winsizey cropmask cropl cropr cropb cropt").split())


def _moves(name: Any) -> bool:
    low = str(name).lower()
    if "xformop" in re.sub(r"[^a-z]", "", low):
        return True
    return re.sub(r"[^a-z]", "", low.rsplit("/", 1)[-1].rsplit(":", 1)[-1]) in _PLACES and not re.search(r"\d", low.rsplit("/", 1)[-1])


def _new(worker, given) -> bool:
    made = getattr(worker, "_made", None)
    node = str(given.get("node") or given.get("camera") or given.get("prim_path") or "")
    return _on_a_new_node(worker, given) or callable(made) and any(
        node and (node == path or node == path.rsplit("/", 1)[-1]) for path in made() or ())


def fit(worker, tool: str, given: Any) -> Tuple[Any, Optional[list]]:
    """``(what may be sent, what was left out)``. None to send: nothing but a move was in the call.
    ``(given, None)``: the call goes as it is."""
    if tool not in camera_stays.TOOLS or not isinstance(given, dict) or _new(worker, given):
        return given, None
    place = tool == "synapse_place_camera"
    if getattr(worker, "_camera_going", False) or place and not given.get("camera"):
        return given, None
    parms = given.get("parms")
    if isinstance(parms, str):
        try:
            parms = json.loads(parms)
        except ValueError:
            parms = None
    parms = parms if isinstance(parms, dict) else {}
    alone = next((given[k] for k in ("parm", "attribute", "attribute_name", "usd_attribute") if given.get(k)), None)
    lens = asks_only_for_the_lens(worker._asked())
    moves = _moves if lens else camera_stays.places
    out = ["its place"] if place else [str(n) for n in parms if moves(n)] + ([str(alone)] if alone and moves(alone) else [])
    if not out:
        return given, None
    if not lens:
        from synapse.panel.new_camera_hold import asks_for_a_new_camera
        if place and asks_for_a_new_camera(worker._asked()):
            return given, None                          # new_camera_hold makes a new one of it
        said = camera_stays.asked(worker, given, place)
        if said != camera_stays.STAY:
            if said == camera_stays.UNCLEAR:
                worker._camera_perhaps = (str(given.get("camera") or given.get("prim_path") or given.get("node") or "the camera"), out)
            return given, None
    worker._lens_line = lens
    if place:
        return None, out
    kept = {k: v for k, v in given.items() if not (alone and moves(alone) and k in ("parm", "value", "attribute", "attribute_name", "usd_attribute"))}
    if parms:
        kept["parms"] = {n: v for n, v in parms.items() if not moves(n)}
        if not kept["parms"]:
            del kept["parms"]
    return (kept if kept.get("parms") or kept.get("parm") or kept.get("flags") else None), out


def goes(worker, block: dict) -> dict:
    """Send a move on a line that may not have asked for it, and remember it for the line under the reply."""
    (camera, out), worker._camera_perhaps, worker._camera_going = worker._camera_perhaps, None, True
    try:
        result = worker._execute_tool_block(block)
    finally:
        worker._camera_going = False
    if not result.get("is_error"):
        moved = worker.__dict__.setdefault("_camera_moved", {})
        moved[camera] = list(dict.fromkeys([*moved.get(camera, ()), *out]))
    return result


def _told(out, lens=True) -> str:
    if not lens:
        return ("The artist's line doesn't ask for a camera move, so %s wasn't written and the camera stays where it was. Do the rest of what was asked, "
                "say so in your reply, and don't move the camera another way. If the artist wants it moved, they say so in their next line." % ", ".join(out))
    return ("The artist asked for the lens alone, so %s wasn't written and the camera stays where it was. Say so in your reply, and don't move it "
            "another way. If the artist wants a move too, they say so in their next line." % ", ".join(out))


def note(worker) -> str:
    """The line under the reply: the artist reads what was held, whatever the model says about it."""
    held, moved = getattr(worker, "_lens_held", None), getattr(worker, "_camera_moved", None)
    said = ""
    if held:
        said = "\n\nYou asked for %s, so the camera stays where it was. SYNAPSE didn't let your model change %s. If you want a move too, say so." % (
            "the lens" if getattr(worker, "_lens_line", True) else "something else", ", ".join(dict.fromkeys(held)))
    for camera, names in (moved or {}).items():
        said += "\n\nYour model also moved %s (%s). If you didn't want that, say \u201cput the camera back\u201d." % (camera, ", ".join(names))
    return said


def _keep(worker, out) -> None:
    worker._lens_held = [*(getattr(worker, "_lens_held", None) or ()), *out]


def refused(worker, out) -> dict:
    _keep(worker, out)
    return {"error": "Not done. " + _told(out, worker._lens_line) + (" The lens is houdini_set_parm on the camera's focalLength." if worker._lens_line else ""),
            "outcome": "refused", "dispatched": "no", "reason": REASON}


def say_held(worker, result: dict, out) -> dict:
    """The call's answer, with what was left out of it."""
    try:
        body = json.loads(result["content"])
    except (KeyError, TypeError, ValueError):
        return result
    if result.get("is_error") or not isinstance(body, dict):
        return result
    _keep(worker, out)
    body["left_out"] = _told(out, worker._lens_line)
    return dict(result, content=json.dumps(body, sort_keys=True))
