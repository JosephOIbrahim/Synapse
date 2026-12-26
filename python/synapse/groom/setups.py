"""Fur on the artist's mesh, built from SideFX's groom nodes in a new object under /obj.

:func:`make` builds it as one undo step and never edits the artist's nodes. The skin is
held on a rest frame, the fur is grown there, and Guide Deform carries it with the live
mesh. Passed in Houdini 22.0.508 on 26 December 2026. ``hou`` is always passed in.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from ..server.node_placement import arrange_children, place_node
from ..sims import h22_recipes as recipes

HAIRS = 120000
PREVIEW = 0.1
#: Point attributes read off the skin: ``density`` by Hair Generate, ``length`` by Guide Process.
MASKS = ("density", "length")
GUIDE_SEGMENTS = 10
#: No hair is wider than its own length over this. Under the fortieth that the groom check
#: allows, because following a bent mesh can shorten a hair a little.
WIDTH_CAP = 50

GUIDES_VEX = """\
int pr; vector uv; xyzdist(1, @P, pr, uv);
vector r = primuv(1, "P", pr, uv);
vector n = normalize(vector(primuv(1, "N", pr, uv)));
if (chi("../CONTROLS/flip")) n = -n;
vector d = normalize(chv("../CONTROLS/comb"));
vector t = d - n * dot(d, n);
float combed = smooth(.05, .35, length(t));  // stand up where the comb has no direction
t = normalize(t);
float L = chf("../CONTROLS/length"), S = chf("../CONTROLS/stand");
vector p = r; @P = r;
int curve = addprim(0, "polyline", @ptnum);
for (int i = 1; i <= %d; i++) {
    float up = lerp(min(1.0, S + .35), S * .6 + .05, i / %d.0);
    up = lerp(1.0, up, combed);
    p += normalize(n * up + t * (1 - up)) * L / %d;
    addvertex(0, curve, addpoint(0, p));
}
setprimattrib(0, "skinprim", curve, pr);
setprimattrib(0, "skinprimuv", curve, uv);
""" % (GUIDE_SEGMENTS, GUIDE_SEGMENTS, GUIDE_SEGMENTS)

MASK_VEX = {
    "density": 'f@density = 1.0 - .6 * chf("../CONTROLS/breakup")\n'
               '    * smooth(.5, .7, noise(@P / (4 * chf("../CONTROLS/length")) + 31.7));\n',
    "length": 'f@length = 1.0 - .6 * chf("../CONTROLS/breakup")\n'
              '    * (1 - smooth(.35, .65, noise(@P / (6 * chf("../CONTROLS/length")) + 7.3)));\n',
}
MASK_NODES = {"density": "DENSITY_MASK", "length": "LENGTH_MASK"}
#: Guide Process drops the guides where length is zero; without this, neighbors would fill in.
#: A mask that isn't there counts as 1, so deleting a mask node doesn't shave the mesh.
BARE_VEX = """\
float d = haspointattrib(0, "density") ? f@density : 1;
if (haspointattrib(0, "length") && f@length <= 0) d = 0;
f@density = d;
"""
#: Guide Process fits a painted value through a range, 0 to 1 by default. Paint can go up to this.
LENGTH_MOST = 10.0

#: Houdini measures the faces in one node, so Python never walks a large mesh face by face.
FACES_VEX = """\
f@fur_area = primintrinsic(0, "measuredarea", @primnum);
int closed = primintrinsic(0, "closed", @primnum);
i@fur_open = 1 - closed;
"""
PACKED = ("PackedPrim", "PackedGeometry", "PackedFragment", "AlembicRef", "Agent")


#: Hand-drawn curves don't say where on the skin they grow, and Hair Generate refuses them
#: without it. Read from each curve's first point.
ROOTED_VEX = """\
int pr; vector uv;
int pts[] = primpoints(0, @primnum);
vector root = point(0, "P", pts[0]);
xyzdist(1, root, pr, uv);
i@skinprim = pr;
v@skinprimuv = uv;
"""

#: A short hair is a fine hair: width goes down with the hair's own length, never up, and stays
#: under the cap even where the preview has thickened fewer hairs to cover the skin.
FINE_VEX = """\
int pts[] = primpoints(0, @primnum);
float own = 0, widest = 0;
for (int i = 0; i < len(pts); i++) {
    vector here = point(0, "P", pts[i]);
    if (i > 0) {
        vector before = point(0, "P", pts[i - 1]);
        own += distance(before, here);
    }
    float w = point(0, "width", pts[i]);
    widest = max(widest, w);
}
float asked = max(chf("../CONTROLS/length"), 1e-9);
float fine = min(1.0, own / asked);
if (widest * fine > own / %d) fine = own / (%d * widest);
for (int i = 0; i < len(pts); i++) {
    float w = point(0, "width", pts[i]);
    setpointattrib(0, "width", pts[i], w * fine);
}
""" % (WIDTH_CAP, WIDTH_CAP)


class Refused(recipes.RecipeError):
    """The mesh can't take fur; the message says why, in the artist's words."""


def _ch(name: str) -> str:
    return 'ch("../CONTROLS/%s")' % name


# --------------------------------------------------------------------------- the mesh


def _category(node) -> str:
    return node.type().category().name()


#: Object types that draw a shape of their own in the viewport.
_NOT_MESH = re.compile(r"(?:cam|cam(?:rig)?|light(?:filter)?|ambient)(?:::[\d.]+)?$")


def _pick_mesh(hou, mesh) -> Tuple[Any, Any]:
    """What was picked (the node passed in, or the selection) and the SOP holding its mesh."""
    picked = [mesh] if mesh is not None else list(hou.selectedNodes())
    if not picked:
        raise Refused("There is no mesh to grow fur on. Select one object or its mesh node.")
    if len(picked) > 1:
        raise Refused("Several objects are selected. Select just the one that gets fur.")
    node = sop = picked[0]
    for above in (node, node.parent()):             # a light's own shape is made of polygons too
        if above is not None and _category(above) == "Object" and _NOT_MESH.search(above.type().name()):
            raise Refused("%s is a camera or a light, not a mesh. Select one object that holds polygons."
                          % above.path())
    if _category(node) != "Sop":                    # a SOP's own displayNode() is None
        show = getattr(node, "displayNode", None)
        sop = show() if callable(show) else None
    if sop is None or _category(sop) != "Sop":
        raise Refused("%s has no mesh. Select an object that holds polygons." % node.path())
    return node, sop


def _counts(geo) -> Tuple[int, int]:
    return geo.intrinsicValue("pointcount"), geo.intrinsicValue("primitivecount")


def _check_mesh(hou, sop):
    """Refuse what can be ruled out before anything is built. Returns the geometry."""
    geo, path = sop.geometry(), sop.path()
    faces = 0 if geo is None else _counts(geo)[1]
    if not faces:
        raise Refused("%s has no mesh: there is nothing in it to grow fur on." % path)
    if any(geo.countPrimType(getattr(hou.primType, kind)) for kind in PACKED):
        raise Refused("%s holds packed geometry. Unpack it, then ask again." % path)
    if geo.countPrimType(hou.primType.Polygon) != faces:
        raise Refused("%s isn't made only of polygons. Convert it to polygons, or blast away "
                      "the other pieces, then ask again." % path)
    return geo


def _size(counts) -> str:
    points, faces = counts
    return "%s point%s and %s face%s" % (format(points, ","), "" if points == 1 else "s",
                                         format(faces, ","), "" if faces == 1 else "s")


def _measure(home, hou, skin, sop, live_counts, rest_frame: int):
    """The rest skin's area and box size. Refuses a mesh that can't carry fur between frames."""
    geo = skin.geometry()
    if geo is None:
        raise recipes.RecipeError("The skin didn't cook on frame %d." % rest_frame)
    rest_counts = _counts(geo)
    if rest_counts != live_counts:
        raise Refused(
            "%s has %s on frame %g, but %s on frame %d, where the fur would be grown. Fur can "
            "only follow a mesh whose points and faces stay the same. Use the mesh from before "
            "the step that changes them, then ask again."
            % (sop.path(), _size(live_counts), hou.frame(), _size(rest_counts), rest_frame))
    # A step for this one read, taken away again.
    faces = _wrangle(home, hou, recipes._Recorder("faces"), "face_facts", "primitive", FACES_VEX, skin)
    read = faces.geometry()
    if read is None:
        raise recipes.RecipeError("The skin's faces couldn't be measured on frame %d." % rest_frame)
    area, open_faces = sum(read.primFloatAttribValues("fur_area")), sum(read.primIntAttribValues("fur_open"))
    faces.destroy()
    if open_faces and open_faces == rest_counts[1]:
        raise Refused("%s holds only open curves, so there is no surface to grow fur on." % sop.path())
    if open_faces:
        raise Refused("%s holds open curves as well as faces (%s of them). Blast them away, then "
                      "ask again." % (sop.path(), format(open_faces, ",")))
    if not area > 0:
        raise Refused("%s has no surface area on frame %d, so there is nowhere for hair to grow."
                      % (sop.path(), rest_frame))
    return area, tuple(geo.boundingBox().sizevec())


# --------------------------------------------------------------------------- building


def _node(parent, hou, rec, base: str, name: str, *inputs):
    node = recipes.create(parent, base, name, rec, name, hou)
    for index, source in enumerate(inputs):
        node.setInput(index, source)
    return node


def _parms(node, rec, **values) -> None:
    for name, value in values.items():
        recipes.set_parm(node, name, value, rec.parms)


def _follow_control(node, hou, name: str, expression: str) -> None:
    """Drive one parm from the controls. Keys already on it would win, so they go first."""
    recipes.clear_keyframes(node, name)
    node.parm(name).setExpression(expression, hou.exprLanguage.Hscript)


def _slider(hou, null, name: str, label: str, value, low, high) -> None:
    if name in ("flip", "myguides"):
        template = hou.ToggleParmTemplate(name, label, default_value=bool(value))
    else:
        kind = hou.IntParmTemplate if name in ("hairs", "restframe") else hou.FloatParmTemplate
        values = tuple(value) if isinstance(value, (list, tuple)) else (value,)
        template = kind(name, label, len(values), default_value=values, min=low, max=high)
    null.addSpareParmTuple(template)


def _wrangle(parent, hou, rec, name: str, over: str, code: str, *inputs):
    node = _node(parent, hou, rec, "attribwrangle", name, *inputs)
    recipes.set_menu(node, "class", over, rec.parms)
    _parms(node, rec, snippet=code)
    return node


def _operation(parent, hou, rec, name: str, token: str, *inputs):
    """A Guide Process node holding one operation."""
    node = _node(parent, hou, rec, "guideprocess", name, *inputs)
    _parms(node, rec, operations=1)
    recipes.set_menu(node, "op1", token, rec.parms)
    return node


def _merge(parent, hou, rec, name: str, path: str):
    node = _node(parent, hou, rec, "object_merge", name)
    _parms(node, rec, objpath1=path)
    recipes.set_menu(node, "xformtype", "local", rec.parms)
    return node


def _on_rest_frame(parent, hou, rec, name: str, source):
    node = _node(parent, hou, rec, "timeshift", name, source)
    _follow_control(node, hou, "frame", _ch("restframe"))
    return node


def _clean_normals(parent, hou, rec, clean_name: str, normal_name: str, source):
    """Point normals made afresh. Both skins go through this, so Guide Deform compares like with
    like. Masks on vertices or faces go too, or they could win over the ones on points."""
    clean = _node(parent, hou, rec, "attribdelete", clean_name, source)
    others = " ".join(("N",) + MASKS)
    _parms(clean, rec, ptdel="N rest", vtxdel=others, primdel=others)
    normals = _node(parent, hou, rec, "normal", normal_name, clean)
    recipes.set_menu(normals, "type", "typepoint", rec.parms)
    return normals


def _build(home, hou, picked, sop, live_counts, painted) -> Dict[str, Any]:
    rec = recipes._Recorder("fur_on_mesh")
    rest_frame = int(round(hou.playbar.playbackRange()[0]))
    controls = _node(home, hou, rec, "null", "CONTROLS")
    _slider(hou, controls, "restframe", "Rest Frame", rest_frame, 0, max(240, 2 * rest_frame))

    # The skin, held still on the rest frame.
    skin_in = _merge(home, hou, rec, "skin_in", picked.path())
    freeze = _on_rest_frame(home, hou, rec, "rest_frame", skin_in)
    normals = _clean_normals(home, hou, rec, "clean_attribs", "normals", freeze)
    last = _node(home, hou, rec, "rest", "store_rest", normals)

    # Sizes, from the skin as it sits on the rest frame, in world units. The masks read the
    # controls, so every control is made before them.
    area, size = _measure(home, hou, last, sop, live_counts, rest_frame)
    length = min(0.04 * math.sqrt(sum(v * v for v in size)), 0.25 * math.sqrt(area))
    count = int(min(4000, max(200, math.ceil(area / length ** 2))))
    reach = 2.5 * math.sqrt(area / count)
    missing = [name for name in MASKS if name not in painted]
    comb = (-1.0, -0.3, 0.0) if size[0] >= size[2] else (0.0, -0.3, -1.0)
    for row in (
            ("length", "Length", length, 0.1 * length, 5 * length),
            ("hairs", "Hairs", HAIRS, 1000, 1000000),
            ("preview", "Preview Fraction", PREVIEW, 0.01, 1.0),
            ("comb", "Comb Direction", comb, -1.0, 1.0),
            ("stand", "Stand Up", 0.3, 0.0, 1.0),
            ("clump", "Clump Size", 0.5 * length, 0.1 * length, 3 * length),
            ("frizz", "Frizz", 0.35, 0.0, 1.0),
            ("breakup", "Break-up", 0.5, 0.0, 1.0),
            ("thickness", "Thickness", 1.0, 0.1, 4.0),
            ("reach", "Guide Reach", reach, 0.2 * reach, 10 * reach),
            ("flip", "Flip Growth", False, 0, 1),
            ("myguides", "Use MY_GUIDES", False, 0, 1)):
        if row[0] != "breakup" or missing:        # painted masks leave it nothing to drive
            _slider(hou, controls, *row)

    for name in missing:
        last = _wrangle(home, hou, rec, MASK_NODES[name], "point", MASK_VEX[name], last)
    bare = _wrangle(home, hou, rec, "bare_skin", "point", BARE_VEX, last)
    skin = _node(home, hou, rec, "null", "SKIN", bare)

    # Guides: SYNAPSE's, or the artist's own.
    roots = _node(home, hou, rec, "scatter", "guide_roots", skin)
    _parms(roots, rec, forcetotal=1, npts=count, relaxpoints=1, pointattribs="", vertattribs="")
    guides = _wrangle(home, hou, rec, "guides", "point", GUIDES_VEX, roots, skin)
    lengths = _operation(home, hou, rec, "painted_length", "setlength", guides, skin)
    recipes.set_menu(lengths, "setlength_mode1", "multiply", rec.parms)
    recipes.set_menu(lengths, "setlength_method1", "scale", rec.parms)
    _parms(lengths, rec, setlength_scalefactor1=1.0)
    recipes.set_menu(lengths, "setlength_scalefactoroverride1", "skinattrib", rec.parms)
    _parms(lengths, rec, setlength_scalefactorattrib1="length",
           setlength_scalefactorinrange1=(0.0, LENGTH_MOST),
           setlength_scalefactoroutrange1=(0.0, LENGTH_MOST))
    mine = _merge(home, hou, rec, "MY_GUIDES", "")
    rooted = _wrangle(home, hou, rec, "my_guides_skin", "primitive", ROOTED_VEX,
                      _on_rest_frame(home, hou, rec, "my_guides_rest", mine), skin)
    pick = _node(home, hou, rec, "switch", "guide_pick", lengths, rooted)
    _follow_control(pick, hou, "input", _ch("myguides"))

    # Dense hair, tapered by its own thickness ramp.
    dense = _node(home, hou, rec, "hairgen", "dense", skin, pick)
    recipes.set_menu(dense, "mode", "surface", rec.parms)
    _parms(dense, rec, forcecount=1, useguides=1, growunguided=0, prune=1, prunestable=1,
           prunethicken=1, maxguidecount=6, maxguideangle=100.0, skinrelativeinterp=1.0)
    recipes.set_menu(dense, "densityoverride", "skinattrib", rec.parms)
    _parms(dense, rec, densityattrib="density", hairprofile=hou.Ramp(
        (hou.rampBasis.Linear,) * 3, (0.0, 0.6, 1.0), (1.0, 0.7, 0.1)))
    _follow_control(dense, hou, "count", _ch("hairs"))
    _follow_control(dense, hou, "influenceradius", _ch("reach"))
    _follow_control(dense, hou, "pruningratio", "1 - " + _ch("preview"))
    _follow_control(dense, hou, "thickness", "min(%s * 2.5 * %.12f / (%s * %s), %s / %d)" % (
        _ch("thickness"), area, _ch("hairs"), _ch("length"), _ch("length"), WIDTH_CAP))

    clump = _node(home, hou, rec, "hairclump", "clump", dense, skin)
    _parms(clump, rec, clumpwithinclumps=0, accuratebundling=0, tightness=0.55, strayrate=0.06)
    recipes.set_menu(clump, "method", "linearblend", rec.parms)
    _follow_control(clump, hou, "clumpsize", _ch("clump"))
    frizz = _operation(home, hou, rec, "frizz", "frizz", clump, skin)
    amount = "0.15 * %s * %s" % (_ch("frizz"), _ch("length"))
    _follow_control(frizz, hou, "frizz_amp1", amount)
    _follow_control(frizz, hou, "frizz_amprand1", "0.5 * " + amount)
    _follow_control(frizz, hou, "frizz_freq1", "4 / " + _ch("length"))
    fine = _wrangle(home, hou, rec, "fine_hair", "primitive", FINE_VEX, frizz)
    still = _node(home, hou, rec, "rest", "fur_rest", fine)

    # Follow the live mesh: fur, rest skin, live skin.
    live_in = _merge(home, hou, rec, "skin_live", picked.path())
    live_normals = _clean_normals(home, hou, rec, "live_clean", "live_normals", live_in)
    live = _node(home, hou, rec, "rest", "skin_now", live_normals, skin)
    follow = _node(home, hou, rec, "guidedeform", "follow_mesh", still, skin, live)
    recipes.set_menu(follow, "deformmethod", "surfacedeform", rec.parms)
    out = _node(home, hou, rec, "null", "FUR", follow)
    out.setDisplayFlag(True)
    out.setRenderFlag(True)
    return {"output": out.path(), "skin": live.path(), "controls": controls.path(),
            "rest_frame": rest_frame, "length": length, "hairs": HAIRS, "preview": PREVIEW,
            "nodes": rec.result["nodes"]}


SETUPS = {
    "fur_on_mesh": ("Fur on mesh", _build,
                    "Guides, dense hair, one round of clumps and frizz, following your mesh."),
}


def make(which: str, hou: Any, mesh: Optional[Any] = None) -> Dict[str, Any]:
    """Build one setup on ``mesh`` or the selection. A refusal leaves nothing behind; a failed
    step removes what it made and raises."""
    title, build, _says = SETUPS[which]
    picked, sop = _pick_mesh(hou, mesh)
    geo = _check_mesh(hou, sop)
    painted = [name for name in MASKS if geo.findPointAttrib(name) is not None]
    ignored = [name for name in MASKS if name not in painted
               and (geo.findVertexAttrib(name) is not None or geo.findPrimAttrib(name) is not None)]
    owner = sop.parent()
    holder = owner
    while _category(holder) == "Sop":               # a mesh node inside a SOP subnet
        holder = holder.parent()
    name = recipes.safe_node_name(owner.name() if owner.path() != "/obj" else sop.name())
    with hou.undos.group("SYNAPSE: " + title):
        home = hou.node("/obj").createNode("geo", name + "_fur")
        try:
            made = build(home, hou, picked, sop, _counts(geo), painted)
            arrange_children(home)
            place_node(home)
        except Exception:
            home.destroy()
            raise
    made.update(home=home.path(), mesh=sop.path(), source=picked.path(), owner=holder.path(),
                painted=painted, ignored=ignored, read_frame=float(hou.frame()))
    return made


def _mask_lines(made) -> List[str]:
    lines = []
    if "density" in made["painted"]:
        lines.append("It reads your painted density.")
    if "length" in made["painted"]:
        lines.append("It reads your painted length, which multiplies the Length slider: 1 is full "
                     "length, 0.5 is half, 0 grows no hair. Paint can go above 1; keep it "
                     "under %g." % LENGTH_MOST)
    does = {"density": "thins the fur in soft patches", "length": "varies its length a little"}
    for name in MASKS:
        if name not in made["painted"]:
            lines.append('Your mesh has no "%s" attribute on its points, so the %s node %s. To '
                         'paint your own, put an Attribute Paint that writes "%s" in its place.'
                         % (name, MASK_NODES[name], does[name], name))
    if made["ignored"]:
        lines.append("Your %s on vertices or faces was not used; move it to points."
                     % " and ".join(made["ignored"]))
    return lines


def _follow_lines(made) -> List[str]:
    rest, read = made["rest_frame"], made["read_frame"]
    if made["source"] == made["mesh"]:
        lines = ["It reads the node %s. Nodes you add after it aren't followed. To follow the "
                 "object's displayed mesh instead, set the path on skin_in and skin_live to %s."
                 % (made["mesh"], made["owner"])]
    else:
        lines = ["It reads whatever %s displays, so nodes you add later are followed, deformers "
                 "included." % made["source"]]
    if read == rest:
        seen = "I only read frame %d, so I don't know if they do." % rest
    else:
        seen = "They match on frames %d and %g, the two I read." % (rest, read)
    lines.append("The fur is grown on frame %d. Rest Frame should show the pose you groom in, "
                 "usually the neutral one. The mesh needs the same points and faces on every "
                 "frame. %s" % (rest, seen))
    lines.append("Each hair moves with the skin at its root and keeps its shape. That suits short "
                 "fur. Long hair that should bend or swing needs moving guides or a simulation "
                 "instead.")
    return lines


def words(which: str, made: Dict[str, Any]) -> str:
    title, _build, says = SETUPS[which]
    shown = int(round(made["hairs"] * made["preview"]))
    lines = [
        "%s: built in %s for %s, as one undo step. %s" % (title, made["home"], made["source"], says),
        "Hairs are about %.3g long. The viewport shows about %s of %s; the full count is one "
        "slider away (Preview Fraction on CONTROLS), so raise it to 1 before you render."
        % (made["length"], format(shown, ","), format(made["hairs"], ",")),
    ]
    lines.append("Shorter hairs are finer, and no hair is wider than a fiftieth of its own length, "
                 "however far Thickness goes.")
    lines += _mask_lines(made)
    lines.append("To use your own guides, draw them from the skin outward at frame %d, set their path on "
                 "MY_GUIDES and turn on Use MY_GUIDES. They are held on the rest frame. If bald "
                 "patches show between them, raise Guide Reach. Length and the painted length "
                 "don't change the length of your guides, though hair still won't grow where the "
                 "painted length is 0. Thickness and frizz are sized from Length, so set it near "
                 "the length of your guides." % made["rest_frame"])
    lines += _follow_lines(made)
    lines.append("If the fur grows inward, turn on Flip Growth.")
    lines.append("Unchecked: I haven't read the cooked hair on your mesh and nothing has been "
                 'rendered. To read the hair, select %s and type "check this fur".' % made["home"])
    return "\n\n".join(lines)


def check(made: Dict[str, Any], hou: Any, frames=None) -> Dict[str, Any]:
    """After a cook, read the fur against the live mesh. Changes nothing."""
    from . import groom_check

    if frames is None:
        frames = sorted({float(made["rest_frame"]), float(hou.frame())})
    return groom_check.read_houdini(hou, hou.node(made["output"]), hou.node(made["skin"]),
                                    frames=frames)
