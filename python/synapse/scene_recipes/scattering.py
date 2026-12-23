"""Scatter copies of one object over a surface: a Scatter Instances node, and a wrangle
that stands the copies on it.

The parameter values follow the Scatter setup SYNAPSE already ships
(``routing/solaris_recipes.py``), minus its camera and slope masks: a mask drops
copies, and this recipe promises a count.

The wrangle is there because of how the node behaves in 22.0.508: it points the copy's own
+Y up on a Z-up stage too, so copies lie on their side; an object that was moved shifts every
copy off its point by as much; and on a ground that faces down they hang under it.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from .appending import Chain, SceneRecipe, cannot_append, leaf, missing_prim
from .contract import BuildPlan, Refusal, SceneFacts, Slot
from .one_node import GEOMETRY

ROOT = "/scatter"
_COUNT = 200
#: The node's Up Axis menu: which way is up in the scene.
_UP = {"Y": 1, "Z": 2}
_STAND = """// Stands each copy on its point. Written by SYNAPSE.
string source = chs("../%(node)s/protogroupprims0");
string copied[] = usd_relationshiptargets(0, @primpath, "prototypes");
int u = %(up)d;                          // the scene's up axis: 1 is Y, 2 is Z
vector up = set(u == 0, u == 1, u == 2);

// The object's own turn and size stay. It is held by its origin, or by the middle of its
// base when the origin is outside it or high up in it.
matrix place = usd_worldtransform(0, source);
vector origin = cracktransform(0, 0, 0, {0, 0, 0}, place);
// usd_getbbox answers in the object's own space, so its corners are taken to the world.
vector own_low, own_high;
usd_getbbox(0, source, "default", own_low, own_high);
vector low = {1e30, 1e30, 1e30}, high = {-1e30, -1e30, -1e30};
if (min(own_high - own_low) >= 0) {
    for (int i = 0; i < 8; i++) {
        vector corner = set(i & 1 ? own_high[0] : own_low[0], i & 2 ? own_high[1] : own_low[1],
                            i & 4 ? own_high[2] : own_low[2]) * place;
        low = min(low, corner);
        high = max(high, corner);
    }
}
vector hold = origin;
if (high[u] > low[u]) {
    vector rel = (origin - low) / max(high - low, 1e-6);
    int side = 3 - u;                    // the other level axis; the first is X
    if (rel[0] < 0 || rel[0] > 1 || rel[side] < 0 || rel[side] > 1) {
        hold[0] = (low[0] + high[0]) / 2;
        hold[side] = (low[side] + high[side]) / 2;
    }
    if (rel[u] < 0 || rel[u] > 0.25) hold[u] = low[u];
}
translate(place, -hold);
// The node may copy the artist's own object, so the object is never edited: what its own
// transform lacks goes into the copies.
matrix rest = place;
if (len(copied) == 1) rest = invert(usd_localtransform(0, copied[0])) * place;
vector shift = cracktransform(0, 0, 0, {0, 0, 0}, rest);
vector4 lean = eulertoquaternion(radians(cracktransform(0, 0, 1, {0, 0, 0}, rest)), 0);
vector size = cracktransform(0, 0, 2, {0, 0, 0}, rest);

// The node aims each copy's +Y. Turn that to the scene's up, and turn everything over when
// most of the ground faces down.
vector4 aim[] = usd_attrib(0, @primpath, "orientations");
vector4 turn = u == 2 ? quaternion(radians(-90), {1, 0, 0}) : {0, 0, 0, 1};
int down = 0;
foreach (vector4 q; aim) down += dot(qrotate(qmultiply(q, turn), up), up) < 0;
if (down * 2 > len(aim)) turn = qmultiply(turn, quaternion(PI, {1, 0, 0}));
vector at[] = usd_attrib(0, @primpath, "positions");
vector sizes[] = usd_attrib(0, @primpath, "scales");
if (len(sizes) != len(aim)) {
    resize(sizes, len(aim));
    for (int i = 0; i < len(aim); i++) sizes[i] = {1, 1, 1};
}
for (int i = 0; i < len(aim); i++) {
    vector4 stood = qmultiply(aim[i], turn);
    at[i] += qrotate(stood, shift * sizes[i]);
    aim[i] = qmultiply(stood, lean);
    sizes[i] *= size;
}
usd_setattrib(0, @primpath, "positions", at);
usd_setattrib(0, @primpath, "orientations", aim);
usd_setattrib(0, @primpath, "scales", sizes);
"""


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def prepare_scatter(facts: SceneFacts, values: Mapping[str, Any]) -> "BuildPlan | Refusal":
    refusal = cannot_append(facts)
    if refusal:
        return refusal
    source, surface = values["object"], values["surface"]
    refusal = missing_prim(facts, source) or missing_prim(facts, surface)
    if refusal:
        return refusal
    if _inside(source, surface) or _inside(surface, source):
        return Refusal("scatter.same", "%s and %s are the same prim, or one is inside the other."
                       % (source, surface), "Pick an object that is not part of the surface.")
    if not any(p.type in GEOMETRY for p in facts.prims if _inside(p.path, source)):
        return Refusal("scatter.no_object", "%s holds no geometry to copy." % source,
                       "Name a mesh, or a prim above one.")
    if not any(p.type == "Mesh" for p in facts.prims if _inside(p.path, surface)):
        return Refusal("scatter.no_mesh", "%s holds no mesh to scatter on." % surface,
                       "The surface has to be a mesh. A sphere, cube or grid made as a USD shape is not one.")
    if facts.up_axis not in _UP:
        return Refusal("scene.unread", "SYNAPSE could not read which way is up on the stage.",
                       "Nothing was changed.")

    chosen = []
    count = values["count"]
    if count is None:
        count = _COUNT
        chosen.append("%d copies" % count)
    upright = bool(values["upright"])

    chain = Chain(facts)
    name = chain.free("scatter_" + re.sub(r"[^A-Za-z0-9_]", "_", leaf(source)), ROOT)
    root = ROOT + "/" + name
    whole = next(p for p in facts.prims if p.path == surface).type == "Mesh"
    at = chain.add("scatterinstances", name, {
        "primpath": root, "executionmode": 1, "upaxis": _UP[facts.up_axis],
        "scattertargetgeometry": surface if whole else surface + "/**",
        "scattermethod": 0, "scattercount": count, "orient": 0.0 if upright else 1.0,
        # The original is the artist's: it is copied from, never hidden.
        "protopattern": source, "hideprotosourceprims": 0,
        # On by default, and with nothing in that input it leaves the copies without an object.
        "addprototypesfromsecondinput": 0,
        "protogroups": 1, "protogroupprims0": source, "protogroupweight0": 1.0})
    stood = chain.add("attribwrangle", chain.free(name + "_stand"), {
        "primpattern": root + "/pointinstancer",
        "snippet": _STAND % {"node": name, "up": _UP[facts.up_axis]}})
    chain.check("parm", "It copies %s" % source, path=at, parm="protogroupprims0", value=source)
    chain.check("parm", "It asks for %d copies" % count, path=at, parm="scattercount", value=count)
    chain.check("copies", "%d copies are on the stage" % count, at=stood, root=root, count=count)
    return chain.finish(
        "scatter_copies", SCATTER.title, dict(values, count=count, upright=upright),
        ("The original %s stays where it is and still renders." % source,
         "Each copy stands on its origin, or on its base when the origin is not near the bottom.",
         "Copies may overlap each other, or land on walls and undersides. Nothing was checked for that.",
         "All copies are the same size. Change Scale Variation on %s to vary them." % name), chosen)


SCATTER = SceneRecipe(
    "scatter_copies", "Scatter copies on a surface",
    "Scatter copies of one object over a mesh. Not for placing one object.",
    (Slot("object", "prim_path", "prim to copy", required=True),
     Slot("surface", "prim_path", "mesh, or a prim above it, to scatter on", required=True),
     Slot("count", "integer", "how many copies", minimum=1, maximum=100000),
     Slot("upright", "flag", "true: copies stand straight up; false: they follow the surface", default=False)),
    prepare_scatter)
