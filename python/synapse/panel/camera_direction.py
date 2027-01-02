"""The camera goes the way the line says, and as far.

"Move shot_cam 2 units to the left", and the model wrote +2 on X, which is right as that camera looks. Nobody could tell
from the reply. So for a line that says only that, the place the model wants is compared with the place that the words
mean, worked out from where the camera was when the line was typed and the way it looks. Another place isn't written;
the answer to the model has the right values.

Left, right, in and out are the camera's own, as an artist looks through it. Up and down are the world's, and the
camera's own counts as well. Not covered: a line that says more than that, Python, a stage attribute, a camera that
follows something, and things that aren't a camera: whose left is meant isn't known there.
"""
from __future__ import annotations

import logging
import math
import re
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)
REASON = "camera_goes_another_way"
_TOOL, _PLACE = "houdini_set_parm", "synapse_place_camera"

_N = r"(?P<%s>\d+(?:\.\d+)?|\.\d+|half an?|an?|one|two|three|four|five|six|ten)(?: units?)?"
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}
_LITTLE = r"(?:just |slightly |a (?:bit|little|touch|tad|hair|smidge)(?: more)? |some |further |more |straight )*"
_WAY = r"(?:to (?:the|its|his|her) |to |over to the )?(?:(?:camera|cam|screen|frame) ?)?(?P<way>left|right|up|down|upwards?|downwards?|forwards?|backwards?|back|in|out|closer|higher|lower)"
_ORDER = re.compile(
    r"(?:(?:please|pls|now|ok|okay|and|then|just|can you|could you|would you|let's|lets|go ahead and) )*"
    r"(?P<verb>move|shift|slide|nudge|truck|push|pull|bring|dolly|raise|lower|lift|drop|pedestal|boom|track) "
    r"(?:(?:the |my |our |this |that )?(?P<name>[\w/]+?)(?: (?:camera|cam))? )??(?P<l1>%s)"
    r"(?:(?:by )?%s )?(?P<l2>%s)(?:%s)?(?: ?(?:by )?%s)?(?: (?:slightly|a (?:bit|little|touch|tad|hair|smidge)|please|pls|now|thanks|thank you))*"
    % (_LITTLE, _N % "n1", _LITTLE, _WAY, _N % "n2"))
_AXES = {"left": (-1., 0., 0.), "right": (1., 0., 0.), "up": (0., 1., 0.), "down": (0., -1., 0.), "in": (0., 0., -1.), "out": (0., 0., 1.)}
_SAME = {"upward": "up", "upwards": "up", "higher": "up", "downward": "down", "downwards": "down", "lower": "down", "forward": "in", "forwards": "in",
         "closer": "in", "backward": "out", "backwards": "out", "back": "out"}
_BY_VERB = {"raise": "up", "lift": "up", "lower": "down", "drop": "down"}


def read(line: Any) -> Optional[Tuple[str, str, Optional[float]]]:
    """(name or "", way, how far or None) when the line says that and nothing else."""
    from synapse.panel.camera_stays import _plain
    text = re.sub(r"(?<=\d)(?=units?\b)", " ", re.sub(r"[.!,]+(?!\d)", " ", _plain(line)))
    text = " ".join(text.split())
    got = _ORDER.fullmatch(text)
    if not got:
        return None
    verb, way = got["verb"], got["way"]
    if way and got["n1"] and got["n2"] or way in ("in", "out") and verb in ("raise", "lower", "lift", "drop"):
        return None
    if way == "back" and not (got["n1"] or got["n2"]) and verb not in ("pull", "dolly", "push", "track"):
        return None                                     # "move it back" may mean to where it was
    way = _SAME.get(way, way) if way else _BY_VERB.get(verb)
    if way is None or _BY_VERB.get(verb, way) != way:
        return None
    said = got["n1"] or got["n2"]
    far = None if not said else .5 if said.startswith("half") else float(_WORDS.get(said) or said)
    name = (got["name"] or "").rsplit("/", 1)[-1]
    return ("" if name in ("it", "that", "this", "the", "camera", "cam") else name), way, far


def _turned(vector, turns, order: str):
    """Houdini's rotation of a row vector, in degrees about X, Y and Z, in ``order``."""
    x, y, z = vector
    for letter in order:
        angle = math.radians(turns["xyz".index(letter)])
        c, s = math.cos(angle), math.sin(angle)
        if letter == "x":
            y, z = y * c - z * s, y * s + z * c
        elif letter == "y":
            x, z = x * c + z * s, z * c - x * s
        else:
            x, y = x * c - y * s, x * s + y * c
    return x, y, z


def _ways(way: str, turns, order: str) -> list:
    """What the word may mean, the likeliest first: each a direction of length 1."""
    own = _turned(_AXES[way], turns, order)
    if way in ("up", "down"):
        return [_AXES[way], own]
    flat = math.hypot(own[0], own[2])           # a camera that looks down still goes along the floor for many
    return [own] + ([(own[0] / flat, 0., own[2] / flat)] if flat > .05 else [])


def _look(path: str):
    """(place, turns, order of turns, its node, its prim), or None: this can't say where the camera goes."""
    def look(hou):
        node = hou.node(path) or hou.node("/stage/" + path.rsplit("/", 1)[-1])      # "/cameras/shot_cam" is the prim of that node
        place, turns = (node.parmTuple(n) if node is not None else None for n in ("t", "r"))
        if place is None or turns is None or len(place) != 3 or len(turns) != 3:
            return None
        if any(p.keyframes() for p in (*place, *turns)):
            return None
        for name in ("lookatenable", "lookatpath", "constraintson"):
            parm = node.parm(name)
            if parm is not None and parm.eval():
                return None
        order = node.parm("rOrd")
        order = order.evalAsString() if order is not None else "xyz"
        prim = node.parm("primpath")
        return (place.eval(), turns.eval(), order, node.path(), str(prim.eval()) if prim is not None else "") if sorted(order) == ["x", "y", "z"] else None
    from synapse.panel.named_node import _look as on_main
    return on_main(look, 2., "panel:camera_direction")


def _parms(given: dict) -> dict:
    parms = dict(given["parms"]) if isinstance(given.get("parms"), dict) else {}
    if isinstance(given.get("parm"), str):
        parms[given["parm"]] = given.get("value")
    return parms


def _turns(given: dict, turns) -> bool:
    """It gets another turn too, which the line doesn't say."""
    for name, value in _parms(given).items():
        low = str(name).lower()
        new = dict(zip(range(3), value)) if low in ("r", "rotate") and isinstance(value, (list, tuple)) else (
            {"xyz".index(low[-1]): value} if re.fullmatch(r"r[xyz]|rotate[xyz]", low) else {})
        for at, number in new.items():
            try:
                if abs(float(number) - turns[at]) > 1e-3:
                    return True
            except (TypeError, ValueError, IndexError):
                return True
    return False


def _wanted(given: dict, now) -> Optional[list]:
    """Where this call puts the camera, or None: it doesn't move it, or not with plain numbers."""
    place, moved = list(now), False
    for name, value in _parms(given).items():
        low = str(name).lower()
        if low in ("t", "translate") and isinstance(value, (list, tuple)) and len(value) == 3:
            found = dict(zip((0, 1, 2), value))
        elif re.fullmatch(r"t[xyz]|translate[xyz]", low):
            found = {"xyz".index(low[-1]): value}
        else:
            continue
        for at, number in found.items():
            try:
                place[at] = float(number)
            except (TypeError, ValueError):
                return None
            moved = True
    return place if moved else None


def _close(a, b, far: float) -> bool:
    return math.dist(a, b) <= max(.02 * far, 1e-4)


def wrong(worker, tool: str, given: Any) -> Optional[str]:
    """What to tell the model when this call takes the camera another way than the line says, or None."""
    from synapse.panel import camera_stays
    if tool not in (_TOOL, _PLACE) or not isinstance(given, dict):
        return None
    try:
        said = read(worker._asked())
        placed = tool == _PLACE                     # that tool turns a camera to something, which the line doesn't say
        path = str(given.get("camera" if placed else "node") or "")
        if said is None or not path:
            return None
        path = path if path.startswith("/") else ("/stage/" if placed else "/") + path
        if not placed and not ((_wanted(given, (0, 0, 0)) or _turns(given, (1e9,) * 3)) and camera_stays._is_camera({**given, "node": path})):
            return None
        name, way, far = said
        leaf = path.rstrip("/").rsplit("/", 1)[-1]
        seen = _look(path)
        if seen is None or name and not any(_same_name(name, p) for p in (path, seen[3], seen[4]) if p):
            return None
        path, began = seen[3], worker.__dict__.setdefault("_camera_began", {})
        began.setdefault(path, seen[0])
        start, ways = began[path], _ways(way, seen[1], seen[2])
        turned = not placed and _turns(given, seen[1])
        if not placed:
            goal = _wanted(given, seen[0])
            if goal is None and not turned:
                return None                             # the turn that it has already
            goal = goal or list(seen[0])
            step = [b - a for a, b in zip(start, goal)]
            there = any(_close(goal, [s + far * d for s, d in zip(start, one)], far) for one in ways) if far is not None else (
                math.hypot(*step) > 1e-6 and any(sum(a * b for a, b in zip(step, one)) > .7 * math.hypot(*step) for one in ways))
            if there and not turned:
                return None
            if there:
                moves = {n: v for n, v in _parms(given).items() if re.fullmatch(r"t[xyz]?|translate[xyz]?", str(n).lower())}
                return "Not done. This also turns %s, and the line says nothing of a turn%s" % (
                    leaf, ". The place is right: call houdini_set_parm with node %s and parms %s." % (path, _json(moves)) if moves
                    else ": it is where the line wants it already, so leave it.")
    except Exception:  # noqa: BLE001 -- no Houdini, or a busy one: the call goes as it did before
        logger.debug("the way of a camera move was not checked", exc_info=True)
        return None
    along, others = ways[0], " The line says nothing of a turn, so the camera keeps how it looks."
    if far is not None:
        values = {n: round(s + far * d, 4) + 0. for n, s, d in zip(("tx", "ty", "tz"), start, along)}
        return ("Not done. %s was at %s. %s %g for this camera is %s: call houdini_set_parm with node %s and parms %s."
                % (leaf, _three(start), way.capitalize() if way not in ("in", "out") else {"in": "Forward", "out": "Back"}[way], far,
                   _three([values[n] for n in ("tx", "ty", "tz")]), path, _json(values)) + others)
    return ("Not done. That isn't %s for %s, which was at %s. As it looks, %s is the direction %s." % (
        {"in": "forward", "out": "back"}.get(way, way), leaf, _three(start), {"in": "forward", "out": "back"}.get(way, way), _three([round(d, 3) + 0. for d in along])) + others)


def _same_name(said: str, path: str) -> bool:
    """"shot cam", "shot" and "shot_cam" are one camera."""
    one, other = (re.sub(r"camera|cam|[\W_]", "", n.rstrip("/").rsplit("/", 1)[-1].lower()) for n in (said, path))
    return one == other


def _three(numbers) -> str:
    return "(%s)" % ", ".join("%g" % round(n, 4) for n in numbers)


def _json(values) -> str:
    import json
    return json.dumps(values)


def refused(text: str) -> dict:
    return {"error": text, "outcome": "refused", "dispatched": "no", "reason": REASON}
