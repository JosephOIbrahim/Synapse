"""Scatter copies of one object over a surface, with one Scatter Instances node.

The parameter values follow the Scatter setup SYNAPSE already ships
(``routing/solaris_recipes.py``), minus its camera and slope masks: a mask drops
copies, and this recipe promises a count.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from .appending import Chain, SceneRecipe, cannot_append, leaf, missing_prim
from .contract import BuildPlan, Refusal, SceneFacts, Slot
from .one_node import GEOMETRY

ROOT = "/scatter"
_COUNT = 200
#: The node's Up Axis menu: which way up the object was modeled.
_UP = {"Y": 1, "Z": 2}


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
    chain.check("parm", "It copies %s" % source, path=at, parm="protogroupprims0", value=source)
    chain.check("parm", "It asks for %d copies" % count, path=at, parm="scattercount", value=count)
    chain.check("copies", "%d copies are on the stage" % count, at=at, root=root, count=count)
    return chain.finish(
        "scatter_copies", SCATTER.title, dict(values, count=count, upright=upright),
        ("The original %s stays where it is and still renders." % source,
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
