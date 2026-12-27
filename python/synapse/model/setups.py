"""Two modeling setups: a vessel (glass, bottle, bowl) and a cut and bevel of the artist's own mesh.

:func:`make` builds one in its own geometry object under ``/obj`` as one undo step, and never
edits, hides or renames the artist's objects. ``hou`` is passed in. Runs on Houdini's main thread.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..core import undo_record
from ..server.node_placement import arrange_children, place_node
from ..sims import h22_recipes as recipes
from ..touched import capture
from . import mesh_check
from .vex import TINY_FACES, VESSEL_PROFILE

logger = logging.getLogger(__name__)

SETUPS = {
    "vessel": ("Vessel", "A glass, bottle or bowl with a real wall and lip, and the liquid as its own piece."),
    "cut_and_bevel": ("Cut and bevel", "Your cutters are taken out of your body, then the edges where they meet it are beveled."),
}

#: Meters: height; width, neck, wall and base as ratios (of height, width, width, wall).
SHAPES = {
    "glass": {"index": 0, "height": .14, "width": .57, "neck": .36, "wall": .03, "base": 4.0},
    "bottle": {"index": 1, "height": .30, "width": .25, "neck": .36, "wall": .04, "base": 2.5},
    "bowl": {"index": 2, "height": .07, "width": 2.3, "neck": .36, "wall": .02, "base": 2.0},
}
FILL, SIDES = .7, 96
BEVEL_STEPS, EDGE_ANGLE, CUSP_ANGLE = 3, 30.0, 60.0
#: Bevel size is the smaller of these shares of the body's middle size and the smallest cutter's size.
BEVEL_OF_BODY, BEVEL_OF_CUTTER = .008, .08

#: The body picks itself only when its bounds hold this many times the volume of the next object's.
BODY_LEAD = 4.0
#: The Boolean's edges where the cutters meet the body, and every edge over the angle.
SEAMS, HARD = "abseams", "hard"
#: PolyBevel leaves faces shrunk to a point where a curved seam's bevel meets itself (4 of 3,920
#: in 22.0.508). A face smaller than this share of the bevel is closed up; whole faces are bigger.
TINY_FACE = .01
#: Building reads this many faces at most, because Houdini waits: 200,000 took 28 s in 22.0.508.
CHECK_FACES = 50_000
EDGE_PICK = 'ifs(ch("../CONTROLS/bevel_all_hard_edges"), "%s", "%s")' % (HARD, SEAMS)

_POLYGONS = ("Polygon", "PolySoup")


class Refused(recipes.RecipeError):
    """The setup was not built; the message says why in the artist's words."""


def make(which: str, hou: Any, *, shape: str = "glass", selected: Optional[List[Any]] = None,
         body: Any = None, match_height: bool = False) -> Dict[str, Any]:
    """Build one setup. ``selected`` defaults to Houdini's selection.

    ``shape`` and ``match_height`` are for the vessel, which is a usual real-world size unless
    ``match_height`` asks for the selected object's height. ``body`` names the object to cut;
    without it the biggest is used, if it is clearly the biggest.
    Raises :class:`Refused` before building anything; a failed step removes what was made.
    """
    title = SETUPS[which][0]
    picked = list(hou.selectedNodes() if selected is None else selected)
    if which == "vessel":
        plan, build = _plan_vessel(hou, shape, picked, match_height), _vessel
    else:
        plan, build = _plan_cut(hou, picked, body), _cut_and_bevel
    with undo_record.build("SYNAPSE: " + title, hou.undos) as step:
        home = hou.node("/obj").createNode("geo", which)
        try:
            made = build(home, hou, plan)
            arrange_children(home)
            place_node(home)
            step.made = undo_record.ids(home)
        except Exception:
            home.destroy()
            raise
        made["home"] = home.path()
        if which == "vessel":
            made["facing"] = _face_outwards(home, hou)
        else:
            made["edges_found"] = _edges_found(home)
        capture.step(which, [home.path()], hou)
    check_output(made, hou)
    return made


# -- reading the artist's objects, changing nothing --------------------------

def _category(node) -> str:
    return node.type().category().name()


def _world_box(sop, box, hou):
    owner = sop.parent()
    while not hasattr(owner, "worldTransform"):
        owner = owner.parent()
    matrix = owner.worldTransform()
    low, high = box.minvec(), box.maxvec()
    corners = [hou.Vector3(x, y, z) * matrix
               for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    return ([min(c[i] for c in corners) for i in range(3)],
            [max(c[i] for c in corners) for i in range(3)])


def _read(node, hou) -> Dict[str, Any]:
    """The surface node, its polygons' world bounds. Refuses what it cannot read."""
    name = node.path()
    try:
        sop = node if _category(node) == "Sop" else node.displayNode()
        if sop is None or _category(sop) != "Sop":
            raise Refused("%s has no geometry I can read." % name)
        geo = sop.geometry()
        if geo is None:
            raise Refused("%s did not cook, so I couldn't read it." % sop.path())
        if not any(p.type().name() in _POLYGONS for p in geo.iterPrims()):
            raise Refused("%s has no polygons. Convert it to polygons first." % name)
        source = name
        if sop is not node:                     # Object Merge may take the render node: pin what was read
            render = getattr(node, "renderNode", lambda: None)()
            if render is not None and render.path() != sop.path():
                source = sop.path()
        low, high = _world_box(sop, geo.boundingBox(), hou)
    except Refused:
        raise
    except Exception as exc:  # noqa: BLE001 -- whatever Houdini says, the artist gets one plain line
        logger.debug("%s could not be read", name, exc_info=True)
        raise Refused("I couldn't read %s: %s" % (name, exc)) from exc
    return {"name": name, "sop": sop.path(), "source": source, "geo": geo, "low": low, "high": high,
            "dims": [high[i] - low[i] for i in range(3)]}


def _solid(read, hou) -> bool:
    """Refuse what Boolean can't treat as a solid. False when too big to have been checked."""
    name = read["name"]
    mesh = mesh_check.read_houdini(read["geo"], CHECK_FACES, hou)
    if mesh.unread_faces:
        return False
    if mesh.unread:
        raise Refused("%s can't be used as a solid in a cut. %s Make it all closed polygons and "
                      "ask again." % (name, " ".join(mesh.unread)))
    if mesh_check.measure(mesh.points, mesh.faces)["open"]:
        raise Refused("%s has open edges, and a cut needs closed objects. Close its holes and "
                      "ask again." % name)
    return True


def _volume(read) -> float:
    x, y, z = read["dims"]
    return x * y * z


def _biggest(reads) -> Dict[str, Any]:
    """The body, when one object is clearly the biggest. Otherwise ask."""
    first, second = sorted(reads, key=_volume, reverse=True)[:2]
    if _volume(first) <= 0 or _volume(first) < BODY_LEAD * _volume(second):
        raise Refused("Which one is the body: %s or %s? Their sizes are too close for me to "
                      "pick." % (first["name"], second["name"]))
    return first


def _touches(a, b) -> bool:
    slack = 1e-6 * max(*a["dims"], *b["dims"])
    return all(a["high"][i] >= b["low"][i] - slack and b["high"][i] >= a["low"][i] - slack
               for i in range(3))


def _plan_cut(hou, picked, body) -> Dict[str, Any]:
    nodes = picked if body is None or any(n.path() == body.path() for n in picked) else [body] + picked
    if len(nodes) < 2:
        raise Refused("Select your body and at least one cutter object, then ask again.")
    reads = [_read(n, hou) for n in nodes]
    if len({r["sop"] for r in reads}) != len(reads):
        raise Refused("The same object is picked twice. A cut needs a body and a different cutter.")
    unchecked = [r["name"] for r in reads if not _solid(r, hou)]
    if body is None:
        chosen = _biggest(reads)
    else:
        chosen = reads[[n.path() for n in nodes].index(body.path())]
    cutters = [r for r in reads if r is not chosen]
    for cutter in cutters:
        if not _touches(chosen, cutter):
            raise Refused("%s doesn't reach %s: their bounds don't touch. Move the cutter into the "
                          "body and ask again." % (cutter["name"], chosen["name"]))
    return {"body": chosen, "cutters": cutters, "body_picked": body is not None,
            "unchecked": unchecked,
            "bevel": bevel_size(chosen["dims"], [c["dims"] for c in cutters])}


def bevel_size(body_dims, cutter_dims) -> float:
    """The default bevel: small against the body and against the smallest cutter."""
    body = sorted(body_dims)[1]
    cutter = min(d for dims in cutter_dims for d in dims if d > 0)
    return min(BEVEL_OF_BODY * body, BEVEL_OF_CUTTER * cutter)


def _plan_vessel(hou, shape, picked, match_height) -> Dict[str, Any]:
    if shape not in SHAPES:
        raise Refused("I can make a glass, a bottle or a bowl.")
    ratio = SHAPES[shape]
    read, unread = None, None
    if picked:
        try:
            read = _read(picked[0], hou)
        except Refused as exc:
            unread = str(exc)
    elif match_height:
        unread = "Nothing is selected, so there was no height to match."
    matched = bool(match_height and read and read["dims"][1] > 0)
    height = read["dims"][1] if matched else ratio["height"] * hou.scaleFromMKS("m1")
    width = ratio["width"] * height
    wall = ratio["wall"] * width
    at = None
    if read:  # beside it, on its base height, centered on its Z
        low, high = read["low"], read["high"]
        at = [high[0] + width, low[1], (low[2] + high[2]) / 2]
    return {"shape": shape, "height": height, "width": width, "neck": ratio["neck"] * width,
            "wall": wall, "base": ratio["base"] * wall,
            "size_from": read["name"] if matched else None,
            "beside": read["name"] if read else None, "at": at, "unread": unread}


# -- building ----------------------------------------------------------------

def _record(name):
    return recipes._Recorder(name)


def _add(home, rec, hou, base, name, *inputs):
    node = recipes.create(home, base, name, rec, name, hou)
    for index, source in enumerate(inputs):
        node.setInput(index, source)
    return node


def _expr(node, name, text, hou) -> None:
    parm = node.parm(name)
    if parm is None:
        raise recipes.ParmMissingError("%s has no parm %r" % (node.path(), name))
    parm.setExpression(text, hou.exprLanguage.Hscript)


def _controls(home, rec, hou, specs):
    """A null holding the artist's sliders. ``specs``: (name, label, kind, value, low, high)."""
    node = _add(home, rec, hou, "null", "CONTROLS")
    for name, label, kind, value, low, high in specs:
        if kind == "menu":
            node.addSpareParmTuple(hou.MenuParmTemplate(
                name, label, tuple(str(i) for i in range(len(high))), tuple(high), default_value=value))
            recipes.set_menu(node, name, str(value), rec.parms)
            continue
        if kind == "toggle":
            template = hou.ToggleParmTemplate(name, label, default_value=bool(value))
        else:
            make_template = hou.IntParmTemplate if kind == "int" else hou.FloatParmTemplate
            template = make_template(name, label, 1, default_value=(value,), min=low, max=high)
        node.addSpareParmTuple(template)
        recipes.set_parm(node, name, value, rec.parms)
    return node


def _merge_of(home, rec, hou, name, path, xform):
    node = _add(home, rec, hou, "object_merge", name)
    if path:
        recipes.set_parm(node, "objpath1", path, rec.parms)
    recipes.set_menu(node, "xformtype", xform, rec.parms)
    return node


def _finish(home, rec, hou, source, controls):
    out = _add(home, rec, hou, "output", "OUT", source)
    out.setDisplayFlag(True)
    out.setRenderFlag(True)
    rec.result.update(out=out.path(), controls=controls.path())
    return rec.result


def profile_vex(part: int) -> str:
    """The profile wrangle's code for the glass (0) or the liquid (1)."""
    return VESSEL_PROFILE.replace("int PART = 0;", "int PART = %d;" % part, 1)


def _turned(home, rec, hou, prefix, part, profile):
    """Revolve, weld the pole points, name the piece."""
    turn = _add(home, rec, hou, "revolve", prefix + "_TURN", profile)
    _expr(turn, "divs", 'ch("../CONTROLS/sides")', hou)
    recipes.set_parm(turn, "dir", [0.0, 1.0, 0.0], rec.parms)
    for name, token in (("type", "closed"), ("surftype", "quads"), ("primtype", "poly")):
        recipes.set_menu(turn, name, token, rec.parms)
    recipes.set_parm(turn, "cap", 0, rec.parms)
    recipes.set_parm(turn, "computeuvs", 1, rec.parms)
    weld = _add(home, rec, hou, "fuse", prefix + "_WELD", turn)
    recipes.set_menu(weld, "snaptype", "distancesnap", rec.parms)
    _expr(weld, "tol3d", '1e-5*ch("../CONTROLS/width")', hou)
    recipes.set_parm(weld, "consolidatesnappedpoints", 1, rec.parms)
    recipes.set_parm(weld, "deldegen", 1, rec.parms)
    named = _add(home, rec, hou, "name", prefix + "_NAME", weld)
    recipes.set_menu(named, "class", "primitive", rec.parms)
    recipes.set_parm(named, "name1", part, rec.parms)
    return named


def _vessel(home, hou, plan):
    rec = _record("vessel")
    controls = _controls(home, rec, hou, (
        ("shape", "Shape", "menu", SHAPES[plan["shape"]]["index"], 0, ("Glass", "Bottle", "Bowl")),
        ("height", "Height", "float", plan["height"], 0, 3 * plan["height"]),
        ("width", "Width", "float", plan["width"], 0, 3 * plan["width"]),
        ("neck", "Neck Width (bottle)", "float", plan["neck"], 0, plan["width"]),
        ("wall", "Wall", "float", plan["wall"], 0, .12 * plan["width"]),
        ("base", "Base", "float", plan["base"], 0, .25 * plan["height"]),
        ("fill", "Fill", "float", FILL, .1, .92),
        ("sides", "Sides", "int", SIDES, 24, 256),
        ("use_my_profile", "Use My Profile", "toggle", 0, 0, 1),
    ))
    pieces = []
    for part, prefix in enumerate(("GLASS", "LIQUID")):
        wrangle = _add(home, rec, hou, "attribwrangle", prefix + "_PROFILE")
        recipes.set_menu(wrangle, "class", "detail", rec.parms)
        recipes.set_parm(wrangle, "snippet", profile_vex(part), rec.parms)
        profile = wrangle
        if prefix == "GLASS":
            # Their curve is read in its own space, so it turns around this object's Y axis.
            theirs = _merge_of(home, rec, hou, "MY_PROFILE", "", "none")
            profile = _add(home, rec, hou, "switch", "PROFILE_PICK", wrangle, theirs)
            _expr(profile, "input", 'ch("../CONTROLS/use_my_profile")', hou)
        pieces.append(_turned(home, rec, hou, prefix, prefix.lower(), profile))
    both = _add(home, rec, hou, "merge", "BOTH", *pieces)
    # A liquid drawn from the sliders would not fit the artist's own wall, so it is left out.
    keep = _add(home, rec, hou, "switch", "LIQUID_PICK", both, pieces[0])
    _expr(keep, "input", 'ch("../CONTROLS/use_my_profile")', hou)
    shade = _add(home, rec, hou, "normal", "SHADE", keep)
    recipes.set_menu(shade, "type", "typevertex", rec.parms)
    recipes.set_parm(shade, "cuspangle", CUSP_ANGLE, rec.parms)
    if plan["at"] is not None:
        recipes.set_parm(home, "t", plan["at"], rec.parms)
    made = _finish(home, rec, hou, shade, controls)
    made.update({k: plan[k] for k in ("shape", "height", "width", "size_from", "beside", "unread")})
    return made


def _cut_and_bevel(home, hou, plan):
    rec = _record("cut_and_bevel")
    controls = _controls(home, rec, hou, (
        ("bevel_size", "Bevel Size", "float", plan["bevel"], 0, 5 * plan["bevel"]),
        ("bevel_steps", "Bevel Steps", "int", BEVEL_STEPS, 1, 8),
        ("bevel_all_hard_edges", "Bevel All Hard Edges", "toggle", 0, 0, 1),
        ("edge_angle", "Edge Angle (all hard edges)", "float", EDGE_ANGLE, 1, 90),
    ))
    body = _merge_of(home, rec, hou, "BODY", plan["body"]["source"], "local")
    cutters = [_merge_of(home, rec, hou, "CUTTER_%d" % i, c["source"], "local")
               for i, c in enumerate(plan["cutters"], 1)]
    together = _add(home, rec, hou, "merge", "CUTTERS", *cutters)
    cut = _add(home, rec, hou, "boolean", "CUT", body, together)
    for name, token in (("asurface", "solid"), ("bsurface", "solid"), ("booleanop", "subtract"),
                        ("subtractchoices", "aminusb"), ("detriangulate", "all")):
        recipes.set_menu(cut, name, token, rec.parms)
    for name, value in (("generateabseams", 1), ("useabseamedges", 1), ("abseamedges", SEAMS)):
        recipes.set_parm(cut, name, value, rec.parms)
    hard = _add(home, rec, hou, "groupcreate", "HARD_EDGES", cut)
    recipes.set_parm(hard, "groupname", HARD, rec.parms)
    recipes.set_menu(hard, "grouptype", "edge", rec.parms)
    for name, value in (("groupbase", 0), ("groupedges", 1), ("dominedgeangle", 1)):
        recipes.set_parm(hard, name, value, rec.parms)
    _expr(hard, "minedgeangle", 'ch("../CONTROLS/edge_angle")', hou)
    # PolyBevel may bevel every edge when its group holds nothing, so count the picked edges
    # as points and go around the bevel when there are none.
    edges = _add(home, rec, hou, "grouppromote", "BEVEL_EDGES", hard)
    _expr(edges, "group1", EDGE_PICK, hou)
    recipes.set_menu(edges, "fromtype1", "edges", rec.parms)
    recipes.set_menu(edges, "totype1", "points", rec.parms)
    recipes.set_parm(edges, "newname1", "to_bevel", rec.parms)
    recipes.set_parm(edges, "preserve1", 1, rec.parms)
    bevel = _add(home, rec, hou, "polybevel", "BEVEL", edges)
    _expr(bevel, "group", EDGE_PICK, hou)
    recipes.set_menu(bevel, "grouptype", "edges", rec.parms)
    recipes.set_menu(bevel, "filletshape", "round", rec.parms)
    recipes.set_parm(bevel, "ignoreflatedges", 1, rec.parms)
    recipes.set_parm(bevel, "detectcollisions", 1, rec.parms)
    _expr(bevel, "offset", 'ch("../CONTROLS/bevel_size")', hou)
    _expr(bevel, "divisions", 'ch("../CONTROLS/bevel_steps")', hou)
    tiny = _add(home, rec, hou, "attribwrangle", "TINY_FACES", bevel)
    recipes.set_menu(tiny, "class", "primitive", rec.parms)
    recipes.set_parm(tiny, "snippet", TINY_FACES % TINY_FACE, rec.parms)
    # Only those faces' own points are fused, so pieces that merely touch stay apart. Target Group
    # stays off: a point that is in both groups is a target, and targets don't move.
    closed = _add(home, rec, hou, "fuse", "CLOSE_TINY", tiny)
    recipes.set_menu(closed, "snaptype", "distancesnap", rec.parms)
    for name, value in (("querygroup", "tiny"), ("usetargetgroup", 0),
                        ("consolidatesnappedpoints", 1), ("deldegen", 1)):
        recipes.set_parm(closed, name, value, rec.parms)
    _expr(closed, "tol3d", '%g*ch("../CONTROLS/bevel_size")' % TINY_FACE, hou)
    whole = _add(home, rec, hou, "switch", "TINY_PICK", tiny, closed)
    _expr(whole, "input", 'npointsgroup("../TINY_FACES", "tiny") > 0', hou)
    some = _add(home, rec, hou, "switch", "BEVEL_PICK", edges, whole)
    _expr(some, "input", 'npointsgroup("../BEVEL_EDGES", "to_bevel") > 0', hou)
    shade = _add(home, rec, hou, "normal", "SHADE", some)
    recipes.set_menu(shade, "type", "typevertex", rec.parms)
    recipes.set_parm(shade, "cuspangle", CUSP_ANGLE, rec.parms)
    made = _finish(home, rec, hou, shade, controls)
    made.update(body=plan["body"]["name"], cutters=[c["name"] for c in plan["cutters"]],
                body_picked=plan["body_picked"], bevel=plan["bevel"], unchecked=plan["unchecked"])
    return made


# -- after the cook ----------------------------------------------------------

def _face_outwards(home, hou) -> str:
    """Cook the glass once; if Houdini's own face normals point in, reverse both revolves."""
    try:
        geo = home.node("GLASS_WELD").geometry()
        volume = 0.0
        for prim in geo.prims():
            point = prim.vertices()[0].point().position()
            normal = prim.normal()
            volume += prim.intrinsicValue("measuredarea") * sum(normal[i] * point[i] for i in range(3))
        if volume == 0:
            return "not read"
        if volume < 0:
            for name in ("GLASS_TURN", "LIQUID_TURN"):
                recipes.set_parm(home.node(name), "reversecrosssections", 1)
            return "reversed"
        return "outward"
    except Exception:  # noqa: BLE001 -- the build stands; the words say this was not read
        logger.debug("which way the faces point was not read", exc_info=True)
        return "not read"


def _edges_found(home) -> Optional[int]:
    """Points on the edges picked for the bevel; None when it could not be read."""
    try:
        group = home.node("BEVEL_EDGES").geometry().findPointGroup("to_bevel")
        return 0 if group is None else len(group.points())
    except Exception:  # noqa: BLE001 -- the build stands; nothing is said about the edges
        logger.debug("the picked edges were not read", exc_info=True)
        return None


def check_output(made: Dict[str, Any], hou: Any) -> Optional[List[str]]:
    """Hook: cook the output and run ``mesh_check.check_model`` on it.

    Its lines go in ``made["check"]``, which :func:`words` then says. None when nothing was checked.
    """
    try:
        from . import mesh_check
        out = hou.node(made["out"])
        out.cook()
        result = mesh_check.check_model(out.geometry(), CHECK_FACES, hou)
        lines = [result["read"]] if result.get("read") else []
        for key, label in (("failed", "Failed"), ("unsure", "Unsure"), ("notes", "Noted"),
                           ("passed", "Passed"),
                           ("not_checked", "Not checked")):
            lines += ["%s: %s" % (label, line) for line in result.get(key, ())]
        if not lines:
            return None
    except Exception:  # noqa: BLE001 -- an unchecked result is said to be unchecked
        logger.debug("the model check did not run", exc_info=True)
        return None
    made["check"] = lines
    return lines


def words(which: str, made: Dict[str, Any]) -> str:
    """What was built, what SYNAPSE chose, and what the check found or that nothing was checked."""
    title, says = SETUPS[which]
    parts = ["%s: built in %s, as one undo step. %s" % (title, made["home"], says)]
    if which == "vessel":
        source = ("the height of %s" % made["size_from"] if made.get("size_from")
                  else "a usual size, in your scene's units")
        chose = ("SYNAPSE chose: a %s %.4g tall and %.4g wide (from %s), and the profile, wall, base "
                 "and fill. Change them on %s."
                 % (made["shape"], made["height"], made["width"], source, made["controls"]))
        if made.get("beside"):
            chose += " It stands beside %s, at its base height." % made["beside"]
        if made.get("unread"):
            chose += " " + made["unread"]
        parts.append(chose)
        parts.append(
            "To use your own profile, set the path on MY_PROFILE to your curve and turn on Use My "
            "Profile. The curve must be the full wall section, from the axis, up the outside, over the "
            "lip, down the inside and back to the axis, not the outer line only. Draw it around the Y "
            "axis of its own object. No liquid is made with your own curve. If it looks inside out, "
            "turn on Reverse Cross Sections on GLASS_TURN.")
    else:
        who = "the one you named" if made.get("body_picked") else "the biggest object picked"
        parts.append("Body: %s (%s). Cutters: %s. Your objects are not changed and are still shown; "
                     "turn their display off to see the cut."
                     % (made["body"], who, ", ".join(made["cutters"])))
        parts.append("SYNAPSE chose: bevel size %.4g (from the size of the body and the smallest "
                     "cutter) and %d steps, on the edges where a cutter meets the body. Edges from a "
                     "cutter's own shape, and where two cutters meet, are left sharp. Turn on Bevel "
                     "All Hard Edges to bevel every edge sharper than %d degrees instead, the "
                     "body's own included. Change these on %s."
                     % (made["bevel"], BEVEL_STEPS, EDGE_ANGLE, made["controls"]))
        if made.get("edges_found") == 0:
            parts.append("No edge was found where the cutters meet the body, so nothing is beveled.")
        for name in made.get("unchecked", ()):
            parts.append("%s was not checked for open edges or other primitive types: it has too "
                         "many faces." % name)
    if made.get("check"):
        parts.append("\n".join(made["check"]))
    else:
        parts.append("The result has not been checked. Look it over before you use it.")
    return "\n\n".join(parts)
