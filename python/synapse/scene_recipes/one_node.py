"""Karma settings, material and SOP import: one job each, few nodes."""
from __future__ import annotations

import re
from typing import Any, Mapping

from .appending import Chain, SceneRecipe, base_type, cannot_append, leaf, missing_prim
from .contract import BuildPlan, InnerNode, Refusal, SceneFacts, Slot, Unlock
from .values import COLORS, Word

SETTINGS = "/Render/rendersettings"
MATERIALS = "/materials"
SURFACE = "mtlxstandard_surface"

GEOMETRY = frozenset({
    "Mesh", "Sphere", "Cube", "Cylinder", "Cylinder_1", "Cone", "Capsule", "Capsule_1", "Plane", "Points",
    "BasisCurves", "NurbsCurves", "HermiteCurves", "NurbsPatch", "TetMesh", "Volume", "PointInstancer"})
#: Renderers skip whatever sits under a mesh, a light or a material.
_HOLDS_GEOMETRY = frozenset({"", "Xform", "Scope", "SkelRoot"})
#: SOP names that say nothing about what they hold; the parent's name does.
_PLAIN_ENDS = re.compile(r"(out|output|null)\d*", re.IGNORECASE)


#: What Karma Render Settings writes on the stage for each engine (read in 22.0.508).
_DELEGATES = {"cpu": "BRAY_HdKarma", "xpu": "BRAY_HdKarmaXPU"}


def prepare_karma(facts: SceneFacts, values: Mapping[str, Any]) -> "BuildPlan | Refusal":
    refusal = cannot_append(facts)
    if refusal:
        return refusal
    prims = facts.prims or ()
    settings = [p.path for p in prims if p.type == "RenderSettings"]
    if settings:
        return Refusal("karma.exists", "The stage already has render settings: %s." % ", ".join(settings[:4]),
                       "Change those settings, or display a node before them.")
    cameras = [p.path for p in prims if p.type == "Camera"]
    camera, chosen = values["camera"], []
    if camera is None:
        if not cameras:
            return Refusal("karma.no_camera", "There is no camera on the stage to render from.",
                           "Add a camera first.")
        if len(cameras) > 1:
            more = "" if len(cameras) <= 8 else " and %d more" % (len(cameras) - 8)
            return Refusal("karma.which_camera", "The stage has %d cameras: %s%s."
                           % (len(cameras), ", ".join(cameras[:8]), more), "Say which one to render from.")
        camera = cameras[0]
        chosen.append("Camera %s, the only one on the stage" % camera)
    elif camera not in cameras:
        return missing_prim(facts, camera) or Refusal(
            "karma.not_camera", "%s is not a camera." % camera,
            "Cameras on the stage: %s." % (", ".join(cameras[:8]) or "none"))
    engine, resolution = values["engine"], values["resolution"]
    if engine is None:
        engine = "cpu"
        chosen.append("Karma CPU")
    if resolution is None:
        resolution = (1920, 1080)
        chosen.append("Resolution 1920x1080")

    chain = Chain(facts)
    width, height = resolution
    name = chain.free("karma_settings")
    at = chain.add("karmarendersettings", name, {
        "primpath": SETTINGS, "res_mode": "manual", "engine": engine, "camera": camera})
    # A new node computes the height from the camera and keeps it locked until the
    # resolution menu's callback runs (22.0.508).
    chain.unlocks.append(Unlock(name, "res_mode", {"resolutionx": width, "resolutiony": height}))
    rop = chain.free("render")
    rop_path = chain.add("usdrender_rop", rop, {"rendersettings": SETTINGS}, terminal=True)
    chain.check("parm", "%s uses %s" % (rop, SETTINGS), path=rop_path, parm="rendersettings", value=SETTINGS)
    chain.check("parm", "%s is set to Karma %s" % (name, engine.upper()), path=at, parm="engine", value=engine)
    chain.check("prim", "Render settings are on the stage", at=at, prim=SETTINGS, type="RenderSettings")
    chain.check("prim_attr", "Resolution is %d x %d" % resolution, at=at, prim=SETTINGS,
                attr="resolution", value=(width, height))
    chain.check("prim_attr", "The stage asks for Karma %s" % engine.upper(), at=at, prim=SETTINGS,
                attr="husk:default_delegate", value=_DELEGATES[engine])
    chain.check("rel", "It renders from %s" % camera, at=at, prim=SETTINGS, rel="camera", target=camera)
    return chain.finish(
        "karma_settings", KARMA.title, dict(values, engine=engine, resolution=resolution, camera=camera),
        ("Nothing has been rendered.",
         "The picture file and samples are Houdini's defaults.",
         "The renderer menu on %s was not set. Check that it says Karma %s before rendering."
         % (rop, engine.upper())), chosen)


def prepare_material(facts: SceneFacts, values: Mapping[str, Any]) -> "BuildPlan | Refusal":
    refusal = cannot_append(facts)
    if refusal:
        return refusal
    target, name = values["target"], values["name"]
    refusal = missing_prim(facts, target)
    if refusal:
        return refusal
    under = [p for p in facts.prims if p.path == target or p.path.startswith(target + "/")]
    if not any(p.type in GEOMETRY for p in under):
        return Refusal("material.no_geometry", "%s holds no geometry to put a material on." % target,
                       "Name a mesh, or a prim above one.")

    chain, chosen, still_open = Chain(facts), [], []
    if name is None:
        name = chain.free("material", MATERIALS)
    else:
        refusal = chain.taken(name, MATERIALS)
        if refusal:
            return refusal
    color, roughness, metalness = values["base_color"], values["roughness"], values["metalness"]
    word = next((w for w, rgb in COLORS.items() if rgb == color), None)
    typed = color is not None and not isinstance(color, Word)
    if color is None:
        color, word = COLORS["gray"], "gray"
    if word and not typed:
        chosen.append("Base color %g, %g, %g for %s" % (*color, word))
    if roughness is None:
        roughness = 0.3
        chosen.append("Roughness 0.3")
    if metalness is None:
        metalness = 0.0
        chosen.append("Metalness 0")

    prim = MATERIALS + "/" + name
    library = chain.add("materiallibrary", name, {"matpathprefix": MATERIALS + "/"})
    # base is the color's weight; its default may be below 1 and darken the color.
    parms = {"base": 1.0, "base_colorr": color[0], "base_colorg": color[1], "base_colorb": color[2],
             "specular_roughness": roughness, "metalness": metalness}
    chain.inner.append(InnerNode(inside=name, type=SURFACE, name=name, parms=parms))
    shader = library + "/" + name
    at = chain.add("assignmaterial", chain.free("assign_" + name), {"primpattern1": target, "matspecpath1": prim})
    chain.check("node", "The %s shader is in its library" % name, path=shader, type=SURFACE)
    for parm, label in (("base", "Base weight"), ("base_colorr", "Base color red"),
                        ("base_colorg", "Base color green"), ("base_colorb", "Base color blue"),
                        ("specular_roughness", "Roughness"), ("metalness", "Metalness")):
        chain.check("parm", "%s is %g" % (label, parms[parm]), path=shader, parm=parm, value=parms[parm])
    chain.check("prim", "%s is on the stage" % prim, at=at, prim=prim, type="Material")
    chain.check("bound", "%s wears %s" % (target, name), at=at, prim=target, material=prim)
    if len(under) > 1:
        still_open.append("Parts under %s that already have their own material keep it." % target)
    still_open.append("The look has not been judged in a render.")
    return chain.finish("material", MATERIAL.title,
                        dict(values, name=name, base_color=color, roughness=roughness, metalness=metalness),
                        still_open, chosen)


def prepare_sop_import(facts: SceneFacts, values: Mapping[str, Any]) -> "BuildPlan | Refusal":
    refusal = cannot_append(facts)
    if refusal:
        return refusal
    source, root = values["source"], values["prim_path"]
    found = facts.sources.get(source)
    if not found or found.get("exists") is None:
        return Refusal("sop_import.unread", "SYNAPSE could not read %s." % source, "Check the path.")
    if not found["exists"]:
        return Refusal("sop_import.no_source", "There is no node at %s." % source,
                       "Name a SOP, or a geometry object.")
    # An object with no readable geometry may be a camera or a light.
    if found.get("category") != "Sop" and not (found.get("category") == "Object" and found.get("has_geometry")):
        return Refusal("sop_import.not_sop", "%s is not a SOP or a geometry object." % source,
                       "Name a SOP, or a geometry object.")
    if found.get("has_geometry") is False:
        return Refusal("sop_import.empty", "%s holds no geometry." % source, "Name a node that holds geometry.")

    parts = [p for p in source.split("/") if p]
    word = parts[-2] if len(parts) > 2 and _PLAIN_ENDS.fullmatch(parts[-1]) else parts[-1]
    word = re.sub(r"[^A-Za-z0-9_]", "_", word)
    prims, chosen, still_open = {p.path for p in facts.prims or ()}, [], []
    chain = Chain(facts)
    name = "import_" + word
    if root is None:
        root = "/" + word
        # Both of this recipe's own marks: its node name and its prim path.
        if root in prims and any(n.path == chain.path(name) and base_type(n.type) == "sopimport"
                                 for n in facts.nodes):
            return Refusal("sop_import.again", "%s looks like it already brings %s in, at %s." % (name, word, root),
                           "Give a prim path to bring in a second copy.")
        root = chain.free_prim(root)
        chosen.append("Prim path %s" % root)
    elif root in prims:
        return Refusal("sop_import.prim_taken", "%s is already on the stage." % root, "Give another prim path.")
    above = next((p for p in facts.prims or () if root.startswith(p.path + "/")
                  and p.type not in _HOLDS_GEOMETRY), None)
    if above:
        return Refusal("sop_import.bad_parent", "Geometry under %s would not draw: it is a %s."
                       % (above.path, above.type), "Give a path under a group, or a new one.")
    name = chain.free(name)
    # pathprefix, not primpath: primpath only applies when loading as a reference.
    sop = found.get("sop") or source
    at = chain.add("sopimport", name, {"soppath": sop, "asreference": 0,
                                       "enable_pathprefix": 1, "pathprefix": root})
    chain.check("parm", "It reads %s" % sop, path=at, parm="soppath", value=sop)
    chain.check("parm", "It places geometry under %s" % root, path=at, parm="pathprefix", value=root)
    chain.check("geometry", "Geometry arrived under %s" % root, at=at, root=root)
    if sop != source:
        chosen.append("Reads %s, the SOP %s displays now" % (sop, source))
    if found.get("has_geometry") is None:
        still_open.append("SYNAPSE could not read whether %s holds geometry." % source)
    still_open.append("Geometry with its own full path attribute goes to that path, not under %s." % root)
    still_open.append("Other SOP Import nodes that read the same source were not looked for.")
    return chain.finish("sop_import", SOP_IMPORT.title, dict(values, prim_path=root), still_open, chosen)


KARMA = SceneRecipe(
    "karma_settings", "Karma render settings",
    "New Karma render settings, CPU or XPU.",
    (Slot("engine", "choice", "default cpu", choices=("cpu", "xpu")),
     Slot("resolution", "resolution", "default 1920x1080", minimum=16, maximum=16384),
     Slot("camera", "prim_path", "needed if the stage has several cameras")),
    prepare_karma)

MATERIAL = SceneRecipe(
    "material", "Material",
    "New MaterialX material, made and assigned to a prim in one step. No textures.",
    (Slot("target", "prim_path", "prim to assign to", required=True),
     Slot("name", "name", "material name"),
     Slot("base_color", "color", "[r,g,b] 0-1 or a plain colour word"),
     Slot("roughness", "number", "0-1", minimum=0.0, maximum=1.0),
     Slot("metalness", "number", "0-1", minimum=0.0, maximum=1.0)),
    prepare_material)

SOP_IMPORT = SceneRecipe(
    "sop_import", "SOP import",
    "Bring geometry that already exists in SOPs or /obj onto the stage. Makes no geometry.",
    (Slot("source", "node_path", "exact node named or picked, /obj/geo1/OUT", required=True),
     Slot("prim_path", "prim_path", "where it goes")),
    prepare_sop_import)
