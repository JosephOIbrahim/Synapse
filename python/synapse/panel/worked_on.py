"""What the panel worked on last, for a line that names nothing: "softer, and grey".

The model reads such a line together with the thing it goes on about. Without that it once
turned a fill light grey, right after the artist had asked for a metal chair.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Mapping

logger = logging.getLogger(__name__)
#: What a setup is about, by the value that names it.
_ABOUT = {"material": "target", "light_rig": "subject", "one_light": "name", "camera": "name", "karma_settings": "camera", "scatter_copies": "object", "sop_import": "source"}


def _leaf(path) -> str:
    return str(path or "").rstrip("/").rsplit("/", 1)[-1]


#: Settings that make a surface look as it does.
_LOOK = re.compile(r"color|rough|metal|specular|coat|sheen|opacity|transmission|diffuse|base|ior", re.I)
_OF_A_LIGHT = re.compile(r"\b(?:stops?|exposure|intensity|lights?|lighting|lit|sun|scene|overall)\b", re.I)


def _note(panel, name: str, what: str, nodes, rig: bool = False, look: bool = False, kind: str = "") -> None:
    messages = getattr(panel, "_messages", None)
    panel._worked_on = None if messages is None or not name else (messages, len(messages), name, what, tuple(nodes), rig, look, kind or ("material" if look else ""))


def built(panel, recipe_id: str, title: str, given: Mapping[str, Any], receipt: Mapping[str, Any]) -> None:
    """After a setup was built, once its receipt is in the conversation."""
    made = [p for p in receipt.get("made") or () if isinstance(p, str)]
    name = _leaf(given.get(_ABOUT.get(recipe_id, "")) or (made[0] if made else ""))
    values = ", ".join("%s %s" % (k, v) for k, v in given.items() if v is not None)
    _note(panel, name, "%s%s" % (title, " (%s)" % values if values else ""), made, recipe_id == "light_rig", recipe_id == "material", recipe_id)


def edited(panel, nodes=None) -> None:
    """After an edit to nodes that were there, by the panel or by a finished turn. ``nodes``: they are known
    without their values, and what ``_last_edits`` holds is older."""
    edits = [e for e in getattr(panel, "_last_edits", None) or () if e.get("node")] if not nodes and nodes != () else []
    where = str(nodes[-1] if nodes else edits[-1]["node"] if edits else "")
    values = ", ".join("%s %s" % (e["parm"], e.get("value")) for e in edits[-4:] if e["node"] == where and e.get("parm"))
    _note(panel, _leaf(where), "%s%s" % (_leaf(where), " (%s)" % values if values else ""), [where],
          look=bool(edits) and bool(_LOOK.search(str(edits[-1].get("parm") or ""))) and "light" not in where.lower())


def goes_on(panel, line: str) -> bool:
    """``line`` names nothing and is about the last work. Only right after it: any message in between ends it."""
    from synapse.panel import prompt_drive
    from synapse.prompts import follow
    noted = getattr(panel, "_worked_on", None)
    messages = getattr(panel, "_messages", None)
    if not noted or noted[0] is not messages or noted[1] != len(messages) or not prompt_drive.enabled():
        return False
    before = getattr(panel, "_worked_line", None)
    if before and before[0] == line and before[1] is noted:
        return before[2]
    try:
        on = follow.goes_on(line, noted[2], prompt_drive._world(panel, line).things, rig=noted[5],
                            many=noted[7] == "scatter_copies")
    except Exception:  # noqa: BLE001 -- the line goes on without it, as it always has
        logger.debug("what the line is about was not worked out", exc_info=True)
        on = False
    panel._worked_line = (line, noted, on)
    return on


def opens_a_second(panel, line: str) -> bool:
    from synapse.panel import prompt_drive
    from synapse.prompts import follow, reader
    if not goes_on(panel, line):
        return False
    got = reader.read(line, prompt_drive._world(panel, line))
    return follow.opens_a_second(line, panel._worked_on[7], got.action or "", panel._worked_on[2])


def its_look(panel, line: str) -> bool:
    """"Darker", right after a material: the surface is meant, and no light."""
    return not _OF_A_LIGHT.search(line) and goes_on(panel, line) and panel._worked_on[6]


def context(panel, line: str) -> str:
    """For the model: what ``line`` goes on about, or ""."""
    if not goes_on(panel, line):
        return ""
    what, nodes = panel._worked_on[3:5]
    at = ". Its nodes: %s" % " ".join(nodes[:6]) if nodes else ""
    said = ("SYNAPSE just worked on %s%s. The line below names nothing else in the scene, so read it as about that: "
            "change that, on the nodes that are there, and leave everything else as it is. If it is plainly about something else, leave that alone" % (what, at))
    from synapse.panel import exposure_offer
    return (said + exposure_offer.levels_for(panel)).replace("[", "(").replace("]", ")")
