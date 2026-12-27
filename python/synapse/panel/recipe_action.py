"""Building a recipe the artist picked: the words and the call, with no Qt.

``recipe_picker`` is the list and its fields. This module says what each field
is called, turns what was typed into the recipe's values, and runs the build
through the panel's own executor, so it is one undo step with its integrity
record. No model takes part, and the answer is the receipt read from the scene.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Any, Mapping

from synapse.scene_recipes import library, receipt, surface, values
from synapse.scene_recipes.contract import Refusal
from synapse.scene_recipes.one_node import GEOMETRY

logger = logging.getLogger(__name__)

SIGNED = "Read from the scene by SYNAPSE · no model request"
BUSY = "A task is still running. Wait for it to finish, or stop it, then build."
RUNNING = "Still building the last setup."
WAIT = "A setup is still being built. Wait for it to finish, then try again."
OTHER_SCENE = ("The build was in the scene that was open before, not this one, "
               "so it is not saved to this conversation.")
OTHER_SCENE_EDIT = OTHER_SCENE.replace("The build", "The change", 1)

#: recipe -> value -> (label, what an empty field means).
FIELDS: Mapping[str, Mapping[str, tuple[str, str]]] = {
    "light_rig": {"subject": ("Light this", "Everything on the stage"),
                  "rim": ("Add a rim light", ""),
                  "output": ("End on an OUTPUT null", "")},
    "one_light": {"role": ("Which light", ""),
                  "side": ("From the", "The usual side for that light"),
                  "subject": ("Light this", "Everything on the stage"),
                  "name": ("Name", "SYNAPSE picks one")},
    "camera": {"focal_length": ("Focal length, mm", "50"),
               "name": ("Name", "SYNAPSE picks one"),
               "look_at": ("Frame this", "Everything on the stage")},
    "karma_settings": {"engine": ("Engine", ""),
                       "resolution": ("Resolution", "1920x1080"),
                       "camera": ("Camera", "The only camera on the stage")},
    "material": {"target": ("Assign to", "Press Pick, or type a prim such as /world/chair"),
                 "name": ("Name", "SYNAPSE picks one"),
                 "base_color": ("Color", "red, or 0.6, 0.03, 0.03"),
                 "roughness": ("Roughness, 0 to 1", "The shader's default"),
                 "metalness": ("Metalness, 0 to 1", "The shader's default")},
    "sop_import": {"source": ("Geometry", "/obj/geo1, or pick the node and press Use selected"),
                   "prim_path": ("Place it at", "Named after the geometry")},
    "scatter_copies": {"object": ("Copy this", "Press Pick, or type a prim such as /world/rock"),
                       "surface": ("Onto this mesh", "Press Pick, or type a prim such as /world/ground"),
                       "count": ("How many", "200"),
                       "upright": ("Stand straight up on slopes", "")},
}
SUMMARIES: Mapping[str, str] = {
    "light_rig": "A dome, key and fill, sized to what they light.",
    "one_light": "One new light, placed by its role and by the size of what it lights.",
    "camera": "One camera, placed so its subject fits the frame.",
    "karma_settings": "Karma render settings and a render node. Nothing is rendered.",
    "material": "One MaterialX material, assigned to a prim. No textures.",
    "sop_import": "Geometry that already exists in SOPs, brought onto the stage.",
    "scatter_copies": "Many copies of one object, spread over a mesh. The original stays.",
}
_CAMERAS = ("Camera",)
_GROUPS = ("Xform", "Scope", "SkelRoot")


def typed(recipe_id: str, raw: Mapping[str, Any]) -> "dict | Refusal":
    """The filled-in values, or what to fix. Empty fields are left out."""
    recipe = library.RECIPES[recipe_id]
    given = {}
    for slot in recipe.slots:
        value = raw.get(slot.name)
        value = value.strip() if isinstance(value, str) else value
        if value is None or value == "":
            if slot.required:
                return Refusal("values.missing", "%s is empty." % FIELDS[recipe_id][slot.name][0])
            continue
        if slot.kind == "color" and "," in value:
            value = [part.strip() for part in value.strip("[]() ").split(",")]
        given[slot.name] = value
    checked = values.validate(recipe, given)
    if not isinstance(checked, Refusal):
        return given
    label = next((FIELDS[recipe_id][n][0] for n in given if checked.why.startswith(n + " ")), None)
    if label is None:
        return checked
    return Refusal(checked.code, label + checked.why[checked.why.index(" "):], checked.next_step)


def prims_for(slot_name: str, prims) -> list[str]:
    """The stage's prims worth offering for one field: cameras, or geometry and its groups."""
    prims = prims or ()
    if slot_name == "camera":
        return [p.path for p in prims if p.type in _CAMERAS][:200]
    holds = set()
    for shape in (p.path for p in prims if p.type in GEOMETRY):
        while shape and shape not in holds:
            holds.add(shape)
            shape = shape.rpartition("/")[0]
    return [p.path for p in prims if p.path in holds and (p.type in _GROUPS or p.type in GEOMETRY)][:200]


def call_recipe(recipe_id: str, given: Mapping[str, Any], parent: str):
    """Run the build from OFF the Qt thread. Returns ``(result, error)``."""
    from synapse.panel.tool_executor import ToolExecutor, ToolRequest
    ticket = surface.issue_ticket()
    try:
        request = ToolRequest(tool_use_id="panel-recipe", tool_name=surface.BUILD_TOOL, tool_input={
            "recipe": recipe_id, "recipe_values": dict(given), "parent": parent, surface.TICKET: ticket})
        ToolExecutor().execute_tool_off_main(request)
    finally:
        surface.withdraw(ticket)
    return _on_layer(request.result), str(request.error) if request.error else None


def _on_layer(result: Any) -> Any:
    """What was built goes on SYNAPSE's layer, when the scene has one, and the receipt says so."""
    done = result.get("receipt") if isinstance(result, dict) else None
    if not isinstance(done, dict) or done.get("outcome") not in ("built", "partial") or not done.get("made"):
        return result
    try:
        from synapse.panel import record_action
        said = record_action.from_worker(done["made"], True)
    except Exception:  # noqa: BLE001 -- it is built all the same
        logger.warning("the build was not put on SYNAPSE's layer", exc_info=True)
        return result
    return {**result, "receipt_text": "%s\n\n%s" % (result.get("receipt_text"), said)} if said else result


def outcome(recipe_id: str, parent: str, result: Any, error: str | None) -> tuple[str, str, bool]:
    """``(text, outcome, changed)`` for the chat. No receipt means the build is not confirmed."""
    if isinstance(result, dict) and isinstance(result.get("receipt_text"), str):
        done = result.get("receipt") or {}
        changed = done.get("outcome") in ("built", "partial") or bool(done.get("may_remain"))
        return result["receipt_text"], str(done.get("outcome")), changed
    logger.warning("recipe %s gave no receipt: %s", recipe_id, error)
    lost = receipt.for_lost(library.RECIPES[recipe_id].title, parent)
    if error:
        lost = dataclasses.replace(lost, why="%s: %s" % (lost.why, error))
    return receipt.render_text(lost), lost.outcome, True


def asked(recipe_id: str, given: Mapping[str, Any]) -> str:
    """The pick as the conversation keeps it."""
    told = ", ".join("%s %s" % (k, v) for k, v in given.items())
    return "Build a setup from the list: %s%s." % (
        library.RECIPES[recipe_id].title, " (%s)" % told if told else "")
