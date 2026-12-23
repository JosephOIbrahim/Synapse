"""Every action a prompt can start.

``risk`` decides what a clear request does:

``look``     reads or opens something: runs at once
``tighten``  makes SYNAPSE do or send less: runs at once
``change``   edits the scene in one undo step: runs at once when nothing is left unclear
``consent``  writes files, loosens privacy, or stops work: always asks, and needs a typed yes
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

LOOK, TIGHTEN, CHANGE, CONSENT = "look", "tighten", "change", "consent"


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
        return self.risk


def _recipe(name, title, slots, required=()):
    return Action(name, title, CHANGE, slots, required, recipe=True)


ACTIONS: Mapping[str, Action] = {a.id: a for a in (
    _recipe("light_rig", "Light rig", ("subject", "rim")),
    _recipe("camera", "Camera", ("focal_length", "name", "look_at")),
    _recipe("karma_settings", "Karma render settings", ("engine", "resolution", "camera")),
    _recipe("material", "Material", ("target", "name", "base_color", "roughness", "metalness"), ("target",)),
    _recipe("sop_import", "SOP import", ("source", "prim_path"), ("source",)),
    _recipe("scatter_copies", "Scatter copies", ("object", "surface", "count", "upright"), ("object", "surface")),
    Action("repair_shader", "Shader repair", CHANGE, ("node",), ("node",)),
    Action("scene_report", "Scene report", LOOK),
    Action("spatial_read", "Camera path", LOOK),
    Action("identify_selected", "Identify", LOOK),
    Action("open_render_workspace", "Render workspace", LOOK),
    Action("open_saved_networks", "Saved networks", LOOK),
    Action("open_updates", "Updates", LOOK),
    Action("restore_session", "Previous conversation", LOOK),
    Action("cache_status", "Cache progress", LOOK, ("node",)),
    Action("build_hda", "Digital asset", CONSENT, ("name", "description")),
    Action("cache_start", "Write a cache", CONSENT, ("node",), ("node",)),
    Action("cache_stop", "Stop a cache", CONSENT, ("node",), ("node",)),
    Action("cache_mode", "Cache mode", CONSENT, ("node", "mode"), ("mode",)),
    Action("local_only", "Local only", CONSENT, ("on",), ("on",)),
)}
