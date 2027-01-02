"""Every action a prompt can start. ``risk`` (see ``kinds``) decides what a clear request does."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .commands import COMMANDS
from .kinds import CHANGE, CONSENT, LOOK, TIGHTEN


@dataclass(frozen=True)
class Action:
    id: str
    title: str
    risk: str
    slots: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    recipe: bool = False

    def risk_of(self, values: Mapping[str, Any]) -> str:
        """Turning Local only on sends less, so it does not wait for a yes."""
        if self.id == "local_only" and values.get("on") is True:
            return TIGHTEN
        if self.id == "sight_on" and values.get("python"):      # it starts the program that was named
            return CONSENT
        if self.id == "light_exposure" and values.get("stated") and len(values.get("about") or ()) == 1:
            return CHANGE                                       # "make it 2.5": the artist gave the number
        if self.id == "scene_save" and values.get("sure") and "target" not in values:
            return CHANGE                                       # "save the scene": the order is the yes, for the open file alone
        return self.risk


def _recipe(name, title, slots, required=()):
    return Action(name, title, CHANGE, slots, required, recipe=True)


ACTIONS: Mapping[str, Action] = {a.id: a for a in (
    _recipe("light_rig", "Light rig", ("subject", "rim")),
    _recipe("one_light", "One light", ("role", "side", "subject", "name"), ("role",)),
    _recipe("camera", "Camera", ("focal_length", "name", "look_at")),
    _recipe("karma_settings", "Karma render settings", ("engine", "resolution", "camera")),
    _recipe("material", "Material", ("target", "name", "base_color", "roughness", "metalness"), ("target",)),
    _recipe("sop_import", "SOP import", ("source", "prim_path"), ("source",)),
    _recipe("scatter_copies", "Scatter copies", ("object", "surface", "count", "upright"), ("object", "surface")),
    Action("subnet", "Put in a subnet", CHANGE, ("nodes", "name")),
    Action("sim_setup", "Simulation", CHANGE, ("which",), ("which",)),
    Action("fur_setup", "Fur", CHANGE),
    Action("groom_check", "Groom check", LOOK),
    Action("cloth_make", "Vellum cloth", CHANGE, ("node", "collider", "pin")),
    Action("cloth_check", "Cloth check", LOOK, ("node",), ("node",)),
    Action("cloth_explain", "Cloth controls", LOOK, ("node",)),
    Action("smoke_make", "Smoke", CHANGE, ("node",)),
    Action("smoke_step", "Smoke control", CHANGE, ("node",), ("node",)),
    Action("smoke_check", "Smoke check", LOOK, ("node",), ("node",)),
    Action("smoke_explain", "Smoke controls", LOOK, ("node",)),
    Action("fire_make", "Fire", CHANGE, ("node",)),
    Action("fire_step", "Fire control", CHANGE, ("node",), ("node",)),
    Action("fire_check", "Fire check", LOOK, ("node",), ("node",)),
    Action("fire_explain", "Fire controls", LOOK, ("node",)),
    Action("sim_untested", "Simulations", LOOK, ("name",), ("name",)),
    Action("vessel", "Glass, bottle or bowl", CHANGE, ("shape", "match_height"), ("shape",)),
    Action("cut_and_bevel", "Cut and bevel", CHANGE),
    Action("model_check", "Model check", LOOK),
    Action("repair_shader", "Shader repair", CHANGE, ("node",), ("node",)),
    Action("scene_report", "Scene report", LOOK),
    Action("spatial_read", "Camera path", LOOK),
    Action("identify_selected", "Identify", LOOK),
    Action("open_render_workspace", "Render workspace", LOOK),
    Action("open_saved_networks", "Saved networks", LOOK),
    Action("network_find", "Saved networks", LOOK, ("words",)),
    Action("network_save", "Save a network", CONSENT, ("name", "tags", "nodes"), ("name",)),
    Action("scene_save", "Save the scene", CONSENT, ("how", "name"), ("how",)),
    Action("network_insert", "Insert a saved network", CONSENT, ("saved",), ("saved",)),
    Action("open_updates", "Updates", LOOK),
    Action("restore_session", "Previous conversation", LOOK),
    Action("cache_status", "Cache progress", LOOK, ("node",)),
    Action("cache_check", "Cache up to date", LOOK, ("nodes", "partly"), ("nodes",)),
    Action("dive_trace", "Where it comes from", LOOK, ("node", "what")),
    Action("dive_why", "Why nothing changed", LOOK, ("node", "what")),
    Action("dive_reach", "What it reaches", LOOK, ("node", "what")),
    Action("dive_who", "Who touched this", LOOK, ("node", "what")),
    Action("dive_model", "What a model file expects", LOOK, ("node", "what")),
    Action("dive_cook", "This needs a cook", CONSENT, ("ask",)),
    Action("dive_learn", "Learn this node", CONSENT, ("node", "mode")),
    Action("dive_build", "Add the preview", CONSENT, ("node", "folder")),
    Action("shot_check", "Check this shot", LOOK, ("node",)),
    Action("shot_mark", "Mark a look", CHANGE, ("name", "node")),
    Action("shot_compare", "What changed", LOOK, ("name", "node")),
    Action("shot_cook", "This needs a cook", CONSENT, ("ask",)),
    Action("shot_replace", "Replace a mark", CONSENT, ("name", "node")),
    Action("shot_offer", "Mark a look", CONSENT, ("name", "node")),
    Action("take_back", "Take back SYNAPSE's changes", CONSENT, ("node",)),
    Action("records_strip", "Strip SYNAPSE's records", CONSENT),
    Action("usd_history", "Keep the history in the USD", CONSENT),
    Action("usd_history_off", "No history in the USD", CHANGE),
    Action("own_layer", "SYNAPSE's work on its own layer", CONSENT),
    Action("own_layer_on", "SYNAPSE's layer on", CHANGE),
    Action("own_layer_off", "SYNAPSE's layer off", CHANGE),
    Action("build_hda", "Digital asset", CONSENT, ("name", "description")),
    Action("cache_none", "No File Cache yet", LOOK),
    Action("cache_add", "Add a File Cache", CONSENT, ("node",), ("node",)),
    Action("cache_start", "Write a cache", CONSENT, ("node",), ("node",)),
    Action("cache_stop", "Stop a cache", CONSENT, ("node",), ("node",)),
    Action("cache_mode", "Cache mode", CONSENT, ("node", "mode"), ("mode",)),
    Action("render", "Render", CONSENT, ("frames", "resolution", "samples", "purpose",
                                          "time_limit_minutes", "disk_limit_gb")),
    Action("render_start", "Start the render", CONSENT, ("request_id", "digest", "attempt")),
    Action("render_cancel", "Cancel the render", TIGHTEN, ("job",)),
    Action("pick_model", "Model", CHANGE, ("model",), ("model",)),
    Action("sight_on", "Picture check", CHANGE, ("python",)),
    Action("sight_off", "Picture check", TIGHTEN),
    Action("sight_status", "Picture check", LOOK),
    Action("sight_last", "In the picture", LOOK),
    Action("decision_save", "Save this as a decision?", CONSENT, ("line",)),
    Action("decision_replaces", "Does this replace an earlier decision?", CONSENT, ("id", "rows", "which")),
    Action("decision_setting", "Which setting is this decision about?", CONSENT, ("id", "rows", "which")),
    Action("decisions_along", "Do these decisions still hold?", CONSENT, ("ids", "from")),
    Action("decisions_merged", "Do these decisions hold here too?", CONSENT, ("rows", "from", "records")),
    Action("decision_apply", "Set the decided value?", CONSENT, ("sets",)),
    Action("restore_approved", "Set it back to what was decided?", CONSENT, ("rows", "row")),
    Action("take_back_mine", "Put your own value back to the one before?", CONSENT, ("rows", "row")),
    Action("undo_all", "Undo what SYNAPSE did?", CONSENT, ("plan",)),
    Action("light_exposure", "A light's Exposure", CONSENT, ("lights", "about", "by", "to")),
    Action("held_edit", "This goes against a saved decision", CONSENT, ("tool", "input", "found", "more", "line")),
    Action("render_status", "Render progress", LOOK),
    Action("local_only", "Local only", CONSENT, ("on",), ("on",)),
    *(Action(c.id, c.title, c.risk) for c in COMMANDS),
)}
