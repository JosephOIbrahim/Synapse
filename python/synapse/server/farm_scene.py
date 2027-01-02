"""What a render of the saved scene would start from: which node, and that scene's own size and samples.

A final used to start at 256 by 256 with 8 samples, whatever the scene's render settings said. Nothing cooks
here: a stage that Houdini holds is read, and otherwise the settings node. What can't be known that way (a
height that follows a camera nobody has cooked) is left out, and the panel asks for it.
On Houdini's main thread; ``hou`` is passed in.
"""
from __future__ import annotations

import logging
from typing import Any

from ..dive import walk
from . import render_uses

_log = logging.getLogger(__name__)
_PRIMARY, _PATH_TRACED = "karma:global:samplesperpixel", "karma:global:pathtracedsamples"
_CONVERGENCE = "karma:global:convergence_mode"      # its name on the stage, seen in 22.0.508


def sources(hou: Any) -> list:
    """The Solaris nodes a render could be made from: the selected ones, then the one shown."""
    found = [node for node in hou.selectedNodes() if node.type().category() == hou.lopNodeTypeCategory()]
    stage = hou.node("/stage")
    shown = stage.displayNode() if stage is not None else None
    if shown is not None and all(n.path() != shown.path() for n in found):
        found.append(shown)
    return found


def starts_from(node: Any) -> dict:
    """``{"width", "height", "samples": {profile: number}}``, each only when it is known."""
    try:
        return _starts_from(node)
    except Exception:  # noqa: BLE001 -- hou and pxr raise many kinds; the panel asks for what is missing
        _log.warning("the scene's render settings were not read", exc_info=True)
        return {}


def _starts_from(node: Any) -> dict:
    settings = render_uses._settings_node(node)
    held = _held(node) if walk.cooked(node) or walk.held_below(node) else {}
    said = {key: _whole(settings, name) for key, name in (
        ("width", "resolutionx"), ("height", "resolutiony"), ("primary", "samplesperpixel"),
        ("path_traced", "pathtracedsamples"))} if settings is not None else {}
    how = render_uses._text(settings, "res_mode") if settings is not None else ""
    for mode, side in (("autoheight", "height"), ("autowidth", "width")):
        if how == mode:
            said[side] = None                       # it follows the camera, which only the stage knows
    said["convergence"] = render_uses._text(settings, "convergence_mode") if settings is not None else ""
    said.update({key: value for key, value in held.items() if value})
    out = {}
    if said.get("width") and said.get("height"):
        out["width"], out["height"] = said["width"], said["height"]
    # Karma XPU always path traces. Karma CPU does when told to, and otherwise counts primary samples.
    path_traced = "path" in str(said.get("convergence") or "").lower()
    samples = {"workstation": said.get("path_traced"), "local": said.get("path_traced" if path_traced else "primary")}
    samples = {profile: count for profile, count in samples.items() if count}
    if samples:
        out["samples"] = samples
    return out


def _whole(node: Any, name: str):
    text = render_uses._text(node, name)
    return int(text) if text.isdigit() and int(text) > 0 else None


def _held(node: Any) -> dict:
    """The same from the stage that Houdini holds for this node."""
    stage = walk.ask(node, "stage")
    made = render_uses.render_settings(stage) if stage else None
    if not made:
        return {}
    size = made.GetResolutionAttr()
    out = dict(zip(("width", "height"), map(int, size.Get()))) if size and size.HasAuthoredValue() else {}
    prim = made.GetPrim()
    for key, name in (("primary", _PRIMARY), ("path_traced", _PATH_TRACED), ("convergence", _CONVERGENCE)):
        attr = prim.GetAttribute(name)
        if attr and attr.HasAuthoredValue():
            out[key] = attr.Get() if key == "convergence" else int(attr.Get())
    return out
