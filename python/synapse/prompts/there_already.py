"""A setup makes something new. This says when the line is about a thing the scene has.

"Make the chair blue" asks for a change when the chair has a material: a new one beside it would leave the
old one in the scene, and whatever was tuned on it. The first reading of a line knows that. The second one
(``loose``, ``evidence``) rewrites the line into "new material on the chair, blue" and loses it, so the line
as it was typed is held against the scene once more, after every reading (see ``reader.read``).

What it finds goes to the model, which can read and change the thing. A line that asks for a new one in so many
words keeps its setup, and so does a line about a thing the scene doesn't have.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from synapse.scene_recipes.names import PRIM

from . import words
from .world import World

_THE = r"\b(?:the|my|our|this|that|these|those|its|their|existing|current)(?: (?!(?:an?|no|any|some)\b)[\w'-]+){0,3}? "
_NEW = r"\b(?:new|another|second|third|extra|additional|fresh|own|separate|one more)\b"
_MAKES = r"|\b(?:add|create|build|set ?up|rig up|put|place|throw|drop|lay|give|get me)\b"

#: "Call it table_blue" names what is still to be made.
_NAMED = re.compile(r"\b(?:call|called|name|named)\b")
#: The artist says that it has none. What the scene holds may be a leftover, so a card asks.
_HAS_NONE = re.compile(r"\b(?:no|without|never|nobody|hasn't|missing|lacks?)\b[^.;]{0,24}\b(?:material|shader|shaded|look)\b|\bdefault gr[ae]y\b")

_NEW_MATERIAL = re.compile(_NEW + r"|\bdifferent (?:\w+ )?(?:material|shader)\b")
_THE_MATERIAL = re.compile(_THE + r"(?:material|shader|paint|colou?r)s?\b")

_NEW_LIGHTS = re.compile(_NEW + _MAKES)
_THE_LIGHTS = re.compile(_THE + r"(?:lights|lighting|rig|light (?:rig|setup))\b")

#: "This deserves studio lighting": the lighting is what it wants, not what it is called.
_THIS_WANTS = re.compile(r"\b(?:this|that|these|those|my|our|the)(?: (?!light|rig|lit|set-?up)[\w'-]+)?(?: (?:really|badly|still|just|definitely))? (?:needs?|wants?|deserves?|lacks?|could (?:use|do with)|calls for)\b")

_NEW_CAMERA = re.compile(_NEW + r"|\b(?:a|an|add|create|build)\b(?: [\w-]+){0,3} (?:cam|camera|shot)\b")
_THE_CAMERA = re.compile(_THE + r"(?:cam|camera|lens|focal length)\b|^(?:the )?(?:cam|camera) (?:should|needs|has|must)\b")

_NEW_SCATTER = re.compile(r"\b(?:new|another|second|separate) (?:\w+ )?(?:scatter\w*|instancer|set|layer|batch)\b")
#: An amount held against the one there is.
_THAN_NOW = re.compile(r"\b(?:more|fewer|less|twice|double|triple|half|as many|instead|denser|sparser|thicker|thinner)\b")
_SHOULD_BE = re.compile(r"\b(?:should|must|needs? to|has to|have to|ought to) be\b|\b(?:the|my|our|those|these) (?:\w+ )?(?:count|number|amount|density)\b")

_HOLDS_OTHERS = ("Xform", "Scope", "Material", "Shader", "GeomSubset", "")


#: What ``says`` answers. A reading with one of these is still a request, though no setup does it.
MATERIAL_ON_IT = "it has a material, so this may be an edit"
A_MATERIAL = "it is about a material the stage has"
THE_LIGHTS = "it is about the lights the stage has"
THE_CAMERA = "it is about the camera the stage has"
THE_COPIES = "it is about the copies the stage has"
WHYS = (MATERIAL_ON_IT, A_MATERIAL, THE_LIGHTS, THE_CAMERA, THE_COPIES)


def _has_material(path: str, world: World) -> bool:
    """On the prim, or on every shape below it: a chair is often a group, with the material on its parts."""
    if path in world.bound:
        return True
    parts = [k.path for k in world.things if k.kind == PRIM and k.path.startswith(path + "/") and k.type not in _HOLDS_OTHERS]
    return bool(parts) and all(p in world.bound for p in parts)


def _scattered(world: World) -> list:
    """The names of what copies things in this scene."""
    return [k.path.lower() for k in world.things if re.search(r"pointinstancer|scatter|copytopoints|instancer", k.type.lower())]


def says(line: str, action: str, values: Mapping[str, Any], world: World) -> str:
    """Why this line is about a thing the scene has, or "" when a new one may be meant."""
    low = words.norm(line).lower()
    if _NAMED.search(low):
        return ""
    if action == "material" and not _HAS_NONE.search(low) and not _NEW_MATERIAL.search(low):
        target = values.get("target")
        if target and _has_material(target, world):
            return MATERIAL_ON_IT
        if not target and world.bound and _THE_MATERIAL.search(low):
            return A_MATERIAL
    if action == "light_rig" and world.lights and _THE_LIGHTS.search(_THIS_WANTS.sub(" ", low)) and not _NEW_LIGHTS.search(low):
        return THE_LIGHTS
    if action == "camera" and world.cameras and _THE_CAMERA.search(low) and not _NEW_CAMERA.search(low):
        return THE_CAMERA
    if action == "scatter_copies" and not _NEW_SCATTER.search(low):
        there = _scattered(world)
        name = str(values.get("object") or "").rpartition("/")[2].lower().rstrip("s0123456789_")
        # "Not one bowl but 25 instead" copies the bowl, whatever else is scattered here.
        same = not name or any(name in path for path in there) or re.search(r"\b(?:more|fewer|less|as many) %s" % re.escape(name), low)
        if there and same and (_THAN_NOW.search(low) or name and _SHOULD_BE.search(low)):
            return THE_COPIES
    return ""
