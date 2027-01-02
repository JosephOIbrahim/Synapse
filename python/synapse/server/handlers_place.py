"""place_camera and place_light: the model says what was meant, SYNAPSE works out where that is.

Commands
    place_camera   a new camera on its subject, or an existing one turned so that its subject is in the picture
    place_light    one new light of the kind that was asked for: a sun, a sky, an area light

Both build through the recipes' engine (one undo step, cleaned up when it fails) and answer with
what the stage holds afterwards: what the camera sees, whether it looks up or down, which type
the light has. The reply can then say what is so. The arithmetic is in scene_recipes/placing.py.
"""
from __future__ import annotations

import logging
import math
import os
import re
from typing import Any, Dict, List, Optional

from ..core.aliases import resolve_param
from ..core.errors import HoudiniUnavailableError, SynapseUserError
from ..scene_recipes import engine, placing, reader
from ..scene_recipes.appending import cannot_append
from ..scene_recipes.contract import NOT_MET, Refusal
from ..scene_recipes.one_node import GEOMETRY

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    hou = None
    HOU_AVAILABLE = False

logger = logging.getLogger(__name__)

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
#: What a picture stands on or in front of. Left out of "everything", when something else is there.
_AROUND = re.compile(r"(?:^|_)(?:ground|floor|backdrop|cyc|sky|skydome|environment|env|terrain|water|ocean|horizon)(?:_|\d|$)", re.I)


class PlaceHandlerMixin:
    """place_camera and place_light."""

    def _handle_place_camera(self, payload: Dict) -> Dict:
        return self._placed(payload, self._place_camera, "place_camera")

    def _handle_place_light(self, payload: Dict) -> Dict:
        return self._placed(payload, self._place_light, "place_light")

    def _placed(self, payload, work, label):
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()
        from .main_thread import _SLOW_TIMEOUT, run_on_main
        return run_on_main(lambda: work(dict(payload)), timeout=_SLOW_TIMEOUT, label="place:" + label)

    # -- a camera ------------------------------------------------------------------

    def _place_camera(self, payload: Dict) -> Dict:
        given = {"side": _choice(payload, "side", placing.SIDES), "height": _choice(payload, "height", placing.HEIGHTS),
                 "framing": _choice(payload, "framing", tuple(placing.FRAMINGS)),
                 "distance": _number(payload, "distance", 1e-4, 1e9), "focal_length": _number(payload, "focal_length", 4.0, 1200.0),
                 "name": _node_name(payload)}
        facts, stage = _scene(payload)
        given["after"] = _after(payload, facts)
        given["aspect"] = _aspect(stage)
        camera, parts = resolve_param(payload, "camera", required=False), {}
        subject, left_out = _subject(payload, facts, None if camera else parts)     # an approved camera isn't turned to a guess
        facts, bounds = _measured(facts, subject)
        end = _end_of(parts, subject)                       # the rim of a vase is at its top, whether it is a prim or not
        if end and bounds is not None and placing.measure(bounds) is not None:
            bounds = _slice(bounds, end, "Z" if facts.up_axis == "Z" else "Y")
            given["framing"] = None if given["framing"] == "close" else given["framing"]     # it is a close one already
        if bounds is None or placing.measure(bounds) is None:
            raise SynapseUserError("Nothing was made or moved: %s has no size that could be measured." % (
                _list(subject) or "what is on the stage"), suggestion="Name a prim with visible geometry as subject.")
        if camera:
            result = self._turn_camera(str(camera), given, facts, stage, bounds)
        else:
            result = self._built(placing.prepare_camera(facts, given, bounds), payload)
        result["subject"] = subject if subject and not left_out else ["everything on the stage" + (", without %s" % _list(left_out) if left_out else "")]
        if end:
            result["aimed_at"] = "the %s of %s. The rest of it may be cut off, as a shot of a part does." % (end, subject[0])
        else:
            result.update(_sees(facts.parent, result["camera"], subject, given["aspect"]))
        result["frame_checked"] = hou.frame()
        result.update(_part_note(parts, end))
        return result

    def _turn_camera(self, camera: str, given, facts, stage, bounds) -> Dict:
        """An existing camera, turned to the subject. It keeps its place and its lens unless the subject can't fit."""
        from .handlers_spatial import _camera_lops, _is_camera_lop, _resolve_camera, _unreadable
        shown = hou.node(facts.display)
        found = hou.node(camera) if camera.startswith("/") else None
        if found is not None and found.type().category().name() == "Object":
            raise SynapseUserError("Nothing was changed: %s is in /obj, and %s is rendered from its own cameras." % (camera, facts.parent),
                                   suggestion="Leave camera out to make one on the stage.")
        prim, own = (found.parm("primpath").evalAsString(), found) if _is_camera_lop(found) else _resolve_camera(stage, shown, camera)
        nodes = _camera_lops(shown, prim)
        if own is not None and own.path() not in [n.path() for n in nodes]:
            raise SynapseUserError("Nothing was changed: %s isn't on the chain that ends in %s, so nothing is seen through it." % (own.path(), shown.path()),
                                   suggestion="Connect it first with houdini_connect_nodes.")
        if len(nodes) != 1:
            raise SynapseUserError("Nothing was changed: %s is made by %s, so there is no single node to turn." % (
                prim, "%d nodes" % len(nodes) if nodes else "a file or a node that isn't a Camera LOP"),
                suggestion="Make a new camera by leaving camera out.")
        node, prim_ = nodes[0], stage.GetPrimAtPath(prim)
        why = _unreadable(shown, node, prim_)
        from pxr import Gf, UsdGeom
        eye = UsdGeom.Xformable(prim_).ComputeLocalToWorldTransform(hou.frame()).ExtractTranslation()
        typed = Gf.Vec3d(*(node.parm(p).eval() for p in ("tx", "ty", "tz")))
        if why or (eye - typed).GetLength() > 1e-3 * (1.0 + eye.GetLength()):
            raise SynapseUserError("Nothing was changed: %s." % (why or "%s is placed by something above it, not by its own settings" % prim),
                                   suggestion="Make a new camera by leaving camera out, or turn this one by hand.")
        up = "Z" if facts.up_axis == "Z" else "Y"
        focal = given["focal_length"] or node.parm("focalLength").eval()
        wide = node.parm("horizontalAperture").eval()
        fill = placing.FRAMINGS[given["framing"] or "whole"]
        if given["side"] or given["height"] or given["distance"]:       # another place was asked for
            where = {**{k: given[k] for k in ("side", "height", "distance", "framing", "aspect")}, "focal_length": focal, "name": "turned"}
            planned = placing.prepare_camera(facts, where, bounds)
            if isinstance(planned, Refusal):
                raise SynapseUserError(planned.why, suggestion=planned.next_step)
            parms = next(n["parms"] for n in planned[0].nodes if n.get("name") == "turned")
            parms, moved = {k: parms[k] for k in ("tx", "ty", "tz", "rx", "ry", "rz", "clippingRange1", "clippingRange2")}, True
            place, centre = tuple(parms[k] for k in ("tx", "ty", "tz")), placing.measure(bounds)[0]
        else:
            turned = placing.turned(bounds, tuple(eye), up, focal, wide, wide / given["aspect"], fill,
                                    stay=given["framing"] in (None, "whole"))
            if turned is None:
                raise SynapseUserError("Nothing was changed: the subject can't be fitted into the picture of %s." % prim)
            place, centre, moved = turned
            parms = dict(zip(("rx", "ry", "rz"), placing.aim(place, centre, up)))
            if moved:
                parms.update(zip(("tx", "ty", "tz"), place))
            radius, away = placing.measure(bounds)[1], math.dist(place, centre)
            near, far = (node.parm(p) for p in ("clippingRange1", "clippingRange2"))
            if near is not None and near.eval() > max(away - radius, 0.0):
                parms["clippingRange1"] = placing.number(max(away - radius, away * .01) / 100.0)
            if far is not None and far.eval() < away + radius:
                parms["clippingRange2"] = placing.number((away + radius) * 10.0)
        if given["focal_length"]:
            parms["focalLength"] = focal
        order = node.parm("rOrd")
        if order is not None and order.evalAsString() not in ("xyz", ""):
            raise SynapseUserError("Nothing was changed: %s turns in another order than X, Y, Z." % node.path(), suggestion="Turn it by hand.")
        was = {k: node.parm(k).eval() for k in parms if node.parm(k) is not None}
        written = self._handle_set_parm({"node": node.path(), "parms": parms})      # type: ignore[attr-defined]
        if isinstance(written, dict) and written.get("status") in ("refused", "error"):
            return {**written, "camera": prim, "node": node.path()}
        return {"status": "changed", "camera": prim, "node": node.path(), "moved": moved, "set": parms, "value_before": was, "focal_length": focal,
                "distance": placing.number(round(math.dist(place, centre), 4)), "looks": _looks(placing.tilt(place, centre, up)),
                **{k: written[k] for k in ("undo", "undo_label", "undo_group") if isinstance(written, dict) and k in written}}

    # -- a light ---------------------------------------------------------------------

    def _place_light(self, payload: Dict) -> Dict:
        kind = _choice(payload, "kind", tuple(placing.KINDS), required=True)
        given = {"kind": kind, "side": _choice(payload, "side", placing.SIDES), "height": _choice(payload, "height", placing.HEIGHTS),
                 "exposure": _number(payload, "exposure", -30.0, 40.0), "color": _color(payload), "name": _node_name(payload),
                 "picture": _picture(payload, kind)}
        facts, _stage = _scene(payload)
        given["after"] = _after(payload, facts)
        parts: Dict[str, str] = {}
        subject, _left = _subject(payload, facts, parts)
        facts, bounds = _measured(facts, subject)
        result = self._built(placing.prepare_light(facts, given, bounds), payload)
        result.update(_part_note(parts))
        if given["exposure"] is None:
            result["exposure_note"] = "The exposure is a starting value. Say so."
        if kind == "sky":
            result["sky_note"] = "Lit by the picture %s." % given["picture"] if given["picture"] else "An even %s dome without a picture on it." % ("colored" if result["color"] != [1.0, 1.0, 1.0] else "white")
        return result

    # -- both --------------------------------------------------------------------------

    def _built(self, planned, payload) -> Dict:
        if isinstance(planned, Refusal):
            raise SynapseUserError("Nothing was made: " + planned.why, suggestion=planned.next_step)
        from ..core.request_scope import SCOPE_ARG
        plan, said = planned
        done = engine.build(hou, self, plan, scope=payload.get(SCOPE_ARG))
        if done["ok"] is not True:
            raise SynapseUserError(done["error"])
        results = reader.judge(hou, plan, {})
        wrong = [r.found for r in results if r.status == NOT_MET]
        node = done["made"][0]
        wires = [tuple(c[k].rsplit("/", 1)[-1] for k in ("from", "to")) for c in plan.connections]
        name = node.rsplit("/", 1)[-1]
        out = {"status": "created", "node": node, **said,
               "nodes_created": [{"id": name, "path": node}],
               "wired_after": next((a for a, b in wires if b == name), None), "wired_before": next((b for a, b in wires if a == name), None),
               "display_node": hou.node(plan.parent).displayNode().path(), "undo_label": done["undo_label"]}
        if "tilt" in out:
            out["looks"] = _looks(out.pop("tilt"))
        if wrong:
            out["not_as_planned"] = wrong
        if plan.still_open:
            out["still_open"] = list(plan.still_open)
        return {k: v for k, v in out.items() if v is not None}


#: Parts that are at one end of nearly everything that has them. A wheel's rim goes round it, and a face's lip is in the middle.
_ENDS = {**dict.fromkeys("rim lip top lid cap roof".split(), "top"), **dict.fromkeys("base foot feet bottom".split(), "bottom")}
_ROUND_THINGS = re.compile(r"wheel|tire|tyre|head|face|hoop|ring|plate|glasses", re.I)
_SHARE = .15            # of the height


def _end_of(parts: Dict[str, str], subject) -> Optional[str]:
    """"top" or "bottom" when the one thing that was asked for is a part that sits there."""
    if len(parts) != 1 or len(subject) != 1:
        return None
    (name, whole), = parts.items()
    said = {_ENDS.get(w.lower()) for w in re.split(r"[\W_]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.rsplit("/", 1)[-1])) if w.lower() in _PARTS}
    return said.pop() if len(said) == 1 and not _ROUND_THINGS.search(whole.rsplit("/", 1)[-1]) else None


def _slice(bounds, end: str, up: str):
    """The top or the bottom of a box."""
    low, high = (list(map(float, corner)) for corner in bounds)
    at = "XYZ".index(up)
    thick = _SHARE * (high[at] - low[at])
    if end == "top":
        low[at] = high[at] - thick
    else:
        high[at] = low[at] + thick
    return tuple(low), tuple(high)


def _part_note(parts: Dict[str, str], end: Optional[str] = None) -> Dict:
    if end:
        return {"part_note": "%s has no prim of its own, so the camera is aimed at the %s of %s. Say so." % (*next(iter(parts.items()))[:1], end, next(iter(parts.values())))}
    return {"part_note": "%s. Say so." % "; ".join("%s has no prim of its own, so this is for the whole of %s" % one for one in parts.items())} if parts else {}


def _looks(degrees: float) -> str:
    return "level" if abs(degrees) < 1.0 else "%s %g degrees" % ("up" if degrees > 0 else "down", round(abs(degrees), 1))


def _list(names) -> str:
    return ", ".join(names[:4]) + (" and %d more" % (len(names) - 4) if len(names) > 4 else "")


# -- what was sent ---------------------------------------------------------------------

def _choice(payload, key, choices, required=False) -> Optional[str]:
    value = resolve_param(payload, key, required=False)
    if value in (None, ""):
        if required:
            raise SynapseUserError("%s is missing. Use one of: %s." % (key, ", ".join(choices)))
        return None
    text = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    if text not in choices:
        raise SynapseUserError("%s can't be %r. Use one of: %s." % (key, str(value)[:40], ", ".join(choices)))
    return text


def _number(payload, key, low, high) -> Optional[float]:
    value = resolve_param(payload, key, required=False)
    if value in (None, ""):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = math.nan
    if not low <= value <= high:
        raise SynapseUserError("%s has to be a number from %g to %g." % (key, low, high))
    return value


def _node_name(payload) -> Optional[str]:
    name = resolve_param(payload, "name", required=False)
    if name in (None, ""):
        return None
    if not isinstance(name, str) or not _NAME.match(name):
        raise SynapseUserError("%r can't be a node name. Use letters, numbers and underscores." % str(name)[:40])
    return name


def _color(payload) -> Optional[tuple]:
    value = resolve_param(payload, "color", required=False)
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        if value.strip().lower() in placing.COLORS:
            return placing.COLORS[value.strip().lower()]
        value = re.split(r"[\s,]+", value.strip("[]() "))
    try:
        color = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        color = ()
    if len(color) != 3 or not all(0.0 <= v <= 100.0 for v in color):
        raise SynapseUserError("color has to be warm, neutral, cool, or three numbers [r, g, b].")
    return color


def _picture(payload, kind) -> Optional[str]:
    """A dome's picture file. One that isn't there would leave the dome black, so it is refused."""
    path = resolve_param(payload, "picture", required=False)
    if path in (None, ""):
        return None
    if kind != "sky":
        raise SynapseUserError("Nothing was made: only a sky takes a picture.", suggestion="Send kind sky, or leave picture out.")
    path = str(path)
    if not re.search(r"[$`<]", path) and not path.startswith(("op:", "opdef:")) and not os.path.isfile(path):
        raise SynapseUserError("Nothing was made: there is no picture file %s." % path, suggestion="Ask the artist for the file, or leave picture out.")
    return path


# -- the scene ---------------------------------------------------------------------------

def _scene(payload):
    """``(facts, the stage on display)``. Nothing on display is a new, empty network, and there is no stage then."""
    parent = str(resolve_param(payload, "parent", required=False) or "/stage").rstrip("/") or "/"
    facts = reader.scene_facts(hou, parent)
    if facts.parent_exists and facts.category not in (None, "Lop"):
        raise SynapseUserError("Nothing was made: %s isn't a stage network." % parent, suggestion="Leave parent out for /stage.")
    refusal = cannot_append(facts)
    if refusal:
        raise SynapseUserError("Nothing was made or changed: " + refusal.why, suggestion=refusal.next_step)
    return facts, reader._stage(hou.node(facts.display)) if facts.display else None


def _after(payload, facts) -> str:
    after = resolve_param(payload, "after", required=False)
    if after in (None, ""):
        return ""
    after = str(after).strip()
    if after.startswith("/") and any(n.path == after for n in facts.nodes):
        return after
    if not after.startswith("/"):
        return facts.parent.rstrip("/") + "/" + after
    leaf = after.rsplit("/", 1)[-1]                       # a prim path, where the node was meant
    near = [n.path for n in facts.nodes if n.path.rsplit("/", 1)[-1] == leaf]
    return near[0] if len(near) == 1 else after


def _fold(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


#: What people call a part of a thing. "table lamp" is no part of a table, so other words don't count.
_PARTS = frozenset(("rim lip edge edges top bottom base foot feet neck shoulder body belly side sides front back rear face head hair eye eyes nose mouth ear ears hand hands arm arms leg legs wing wings tail "
                    "handle handles spout lid cap knob stem tip point corner corners surface inside interior opening center centre middle half logo label emblem text detail details "
                    "wheel wheels door doors window windows roof hood bonnet bumper grille seat screen button buttons blade hilt grip strap buckle").split())


def _whole_of(name: str, held, shapes) -> Optional[str]:
    """The prim that ``name`` is a part of by its own words: "/vase/rim", "vase_rim" and "rim of the vase" are /vase's. None when that isn't clear, or when it
    would be the group that holds the whole stage."""
    if len(shapes) > 1:
        held = {p for p in held if not all(s.startswith(p + "/") for s in shapes)}
    steps = [s for s in name.strip("/").split("/") if s]
    words = [w for w in re.split(r"[\W_]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", steps[-1] if name.startswith("/") and len(steps) > 1 else name)) if w]
    small = [w.lower() for w in words if w.lower() not in ("of", "the", "s", "its") and not w.isdigit()]
    if name.startswith("/") and len(steps) > 1 and small and all(w in _PARTS for w in small):
        above = "/" + "/".join(steps[:-1])
        return above if above in held else None
    if small and small[-1] not in _PARTS and "of" not in [w.lower() for w in words]:
        return None                                       # "side table", "head lamp": a thing of its own
    rest = [w for w in small if w not in _PARTS]
    if not rest or len(rest) == len(small):
        return None
    same = [p for p in held if _fold(p.rsplit("/", 1)[-1]) == "".join(rest)]
    same = [p for p in same if not any(p.startswith(o + "/") for o in same)]
    return same[0] if len(same) == 1 else None


def _part_prim(name: str, whole: str, held) -> Optional[str]:
    """/vase/rim for "rim of the vase", when there is one."""
    words = [w.lower() for w in re.split(r"[\W_]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.rsplit("/", 1)[-1])) if w.lower() in _PARTS]
    leaf = _fold(whole.rsplit("/", 1)[-1])
    own = [p for p in held if p.startswith(whole + "/") and _fold(p.rsplit("/", 1)[-1]) in ("".join(words), leaf + "".join(words))]
    own = [p for p in own if not any(p.startswith(o + "/") for o in own)]
    return own[0] if len(own) == 1 else None


def _subject(payload, facts, parts: Optional[Dict[str, str]] = None) -> "tuple[List[str], List[str]]":
    """``(the prims to look at, what was left out of everything)``. A name is looked up on the stage. A part without a
    prim of its own stands for its whole when ``parts`` is given, and is put in there; else the whole is only named."""
    wanted = resolve_param(payload, "subject", required=False)
    wanted = [wanted] if isinstance(wanted, str) else list(wanted or ())
    wanted = [str(w).strip() for w in wanted if str(w).strip()]
    prims = facts.prims or ()
    shapes = [p.path for p in prims if p.type in GEOMETRY]
    if not wanted:
        tops = list(dict.fromkeys(path for path in shapes))
        around = [p for p in tops if _AROUND.search(p.rsplit("/", 1)[-1]) or _AROUND.search(p.rsplit("/", 2)[-2] if p.count("/") > 1 else "")]
        rest = [p for p in tops if p not in around]
        return (rest, around) if around and rest and len(rest) <= 200 else ([], [])
    held = {a for s in shapes for a in _above(s)}
    found: List[str] = []
    for name in wanted:
        exact = [p.path for p in prims if p.path == name.rstrip("/")]
        if exact:
            found += exact
            continue
        same = [p.path for p in prims if _fold(p.path.rsplit("/", 1)[-1]) == _fold(name.rsplit("/", 1)[-1]) and p.path in held]
        same = [p for p in same if not any(p.startswith(o + "/") for o in same)]        # /rock, not /rock/rock beside it
        whole = None if same else _whole_of(name, held, shapes)
        own = _part_prim(name, whole, held) if whole else None
        if own:
            same, whole = [own], None
        if whole and parts is not None:
            parts[name] = whole
            same = [whole]
        if len(same) != 1:
            near = same or [p for p in (q.path for q in prims) if p in held and _fold(name) in _fold(p.rsplit("/", 1)[-1])] or sorted(held, key=lambda p: (p.count("/"), p))
            if whole:
                raise SynapseUserError("Nothing was moved: %s has no prim of its own. The nearest is %s." % (name, whole),
                                       suggestion="Send subject \"%s\" to look at the whole of it, or ask the artist." % whole)
            raise SynapseUserError("Nothing was made or moved: %s. On the stage: %s." % (
                "%d prims are called %s" % (len(same), name) if same else "there is no %s on the stage" % name, _list(near) or "no geometry"),
                suggestion="Send subject as one of those paths, or leave it out for everything.")
        found += same
    return list(dict.fromkeys(found)), []


def _above(path: str) -> List[str]:
    parts = path.strip("/").split("/")
    return ["/" + "/".join(parts[:i + 1]) for i in range(len(parts))]


def _measured(facts, subject):
    """The facts with the subject's size read, and the box round it."""
    if not subject:
        return facts, facts.bounds
    read = reader.scene_facts(hou, facts.parent, prim_paths=subject)
    return read, placing.join(read.prim_bounds.get(path) for path in subject)


def _aspect(stage) -> float:
    """The picture's width over its height, from the render settings. 16:9 without them."""
    try:
        for prim in stage.Traverse() if stage else ():
            if prim.GetTypeName() == "RenderSettings":
                size = prim.GetAttribute("resolution").Get()
                if size and size[0] > 0 and size[1] > 0:
                    return float(size[0]) / float(size[1])
    except Exception:  # noqa: BLE001 -- unread: the usual shape
        logger.debug("aspect", exc_info=True)
    return 16.0 / 9.0


def _sees(parent: str, camera: str, subject, aspect: float) -> Dict[str, Any]:
    """What the camera has in the picture now, read from the stage after the change."""
    from ..sight import framing, words
    from ..sight.contract import FAULT, OK
    try:
        shown = hou.node(parent).displayNode()
        stage = reader._stage(shown)
        out: Dict[str, Any] = {"in_picture": [], "not_whole_in_picture": []}
        for path in subject[:6] or [""]:
            checks = [c for c in framing.see(stage, camera, frame=hou.frame(), subject=path, aspect=aspect) if c.name in ("camera", "in_view", "clipping")]
            bad = [c for c in checks if c.answer == FAULT]
            if bad:
                out["not_whole_in_picture"] += [words._check_line(c, "the picture") for c in bad[:2]]
            elif all(c.answer == OK for c in checks):
                out["in_picture"].append(path or "something of the scene")
            else:
                out["not_whole_in_picture"] += [words._check_line(c, "the picture") for c in checks if c.answer != OK][:2]
        return {k: v for k, v in out.items() if v}
    except Exception:  # noqa: BLE001 -- the camera is there; say that it wasn't looked through
        logger.warning("the picture of %s was not checked", camera, exc_info=True)
        return {"picture": "not checked"}
