"""A line the rules can't place, put to the local model as one small question.

The model picks one setup or "none", copies the words that name the things, and fills
in values the line states. The same code as always reads the line too, and wins where the
two differ. A thing, number, color or name that is not in the line is thrown away, and the
result is always a question to the artist. No Qt, no hou, no network: the caller sends ``request``.
"""
from __future__ import annotations

import re
from typing import Any

from synapse.scene_recipes import names
from synapse.scene_recipes.names import NODE, PRIM

from . import reader, words
from .actions import ACTIONS
from .words import Text
from .world import World

NONE = "none"
#: setup -> what it is for, the slot for the main thing, the slot for the place.
SETUPS = {
    "light_rig": ("lights: a new key, fill, dome or rim light setup", "subject", None),
    "camera": ("a new camera", "look_at", None),
    "material": ("a new material or color for one object", "target", None),
    "sop_import": ("bring geometry from /obj (SOPs) onto the stage (Solaris, LOPs)", "source", "prim_path"),
    "scatter_copies": ("many copies of one thing spread over a surface", "object", "surface"),
    "karma_settings": ("Karma render settings: size, XPU or CPU, camera", "camera", None),
    "repair_shader": ("fix a texture or shader node that has a fault", "node", None),
    "cache_start": ("write or run a simulation or file cache now", "node", None),
    "cache_status": ("how far a running cache is", None, None),
    "scene_report": ("a report or summary of the whole scene, or what is broken in it", None, None),
    "identify_selected": ("say what the selected nodes are", None, None),
    "spatial_read": ("check the camera's path, or how near it comes to things", None, None),
    "open_render_workspace": ("open the render window", None, None),
    "open_saved_networks": ("open the list of saved networks", None, None),
    "open_updates": ("open the list of updates and alerts", None, None),
}
#: The reader left these lines alone on purpose, so no second reading may reopen them.
_NEVER = ("it quotes someone", "the setups are switched off", "not one short request", "not on the stage", "so this may be an edit",
          "it names a ", "it asks for one light", "it sets a parameter", "it is about later", "the setup does not cover",
          "not now:", "already done:", "an edit:", "another renderer:", "a render:", "a no:", "code:")
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["job", "thing", "place", "values"],
    "properties": {"job": {"type": "string", "enum": [NONE, *SETUPS]},
                   "thing": {"type": ["string", "null"]}, "place": {"type": ["string", "null"]},
                   "values": {"type": "object", "additionalProperties": False, "properties": {
                       **{n: {"type": "number"} for n in ("focal_length", "count", "roughness", "metalness", "width", "height")},
                       **{n: {"type": "boolean"} for n in ("rim", "upright")},
                       **{n: {"type": "string"} for n in ("color", "name", "engine")}}}},
}
_SYSTEM = (
    "You sort one line that an artist typed in Houdini. Answer with JSON only.\n"
    "job: the ONE thing the artist wants done now:\n%s\n"
    "- none: anything else. Use none for a question about how or why, for changing, moving, deleting or tuning something that is already "
    "there, for a job for later, for a job that is already done, for a job someone else will do, for something the artist "
    "does not want, for two jobs in one line, and when you are not sure.\n"
    "thing: the words in the line that name the main object, copied exactly, or null.\n"
    "place: the words in the line that name the surface or the stage path, copied exactly, or null.\n"
    "values: only what the line states. focal_length in mm; count of copies; roughness and metalness from 0 to 1; width and "
    "height in pixels; rim true or false; upright true if copies stand straight, false if they follow the surface; color as one "
    "word; name for the new thing; engine xpu or cpu. Leave out what the line doesn't say."
) % "\n".join("- %s: %s" % (k, v[0]) for k, v in SETUPS.items())


def worth(first: reader.Reading, line: str) -> bool:
    """Whether one more model call may help. Cheap: most chat never gets here."""
    if first.route == reader.ASK:
        return bool(first.asks or first.left) and not first.options and first.action in SETUPS
    return first.route == reader.PASS and not any(w in first.why for w in _NEVER) and reader.might(line, asked=False) and len(line.split()) <= 45


def request(line: str) -> tuple[str, str, dict]:
    """``(system, line, schema)`` for one answer of about 40 tokens."""
    return _SYSTEM, words.norm(line), SCHEMA


def _thing(said: Any, line: str, slot: str, world: World) -> tuple[str, ...]:
    """What the copied words name. Words that aren't in the line name nothing."""
    if not isinstance(said, str) or not said.strip() or words.norm(said).lower() not in words.norm(line).lower():
        return ()
    said = re.sub(r"^(?:the|this|that|my|our|a|an|some)\s+", "", words.norm(said), flags=re.I)
    if slot == "camera":
        among = tuple(k for k in world.things if k.path in world.cameras)
    elif slot == "node":
        among = tuple(k for k in world.things if k.path in (*world.faults, *world.caches))
    elif slot == "source":
        among = tuple(k for k in world.things if k.kind == NODE and k.path.startswith("/obj/"))
    else:
        among = tuple(k for k in reader._subjects(world) if k.kind == PRIM)
    match = names.find(said, among, selection=world.selection)
    return (match.path,) if match.status == names.ONE else ()


#: value -> the words that must be in the line for a yes-or-no value or a bare 0 or 1 to count.
_SAID = {"rim": r"\brim|\bback|\bbehind|\bedge|\b(?:three|3)\b", "metalness": r"metal|gold|silver|copper|brass|bronze|chrome|steel|alumin|iron|titanium",
         "upright": r"\bup|lean|tilt|straight|align|slope|surface|stand|normal|vertical"}
_FOR = {"light_rig": ("rim",), "camera": ("focal_length", "name"), "material": ("roughness", "metalness", "color", "name"),
        "scatter_copies": ("count", "upright"), "karma_settings": ("engine", "resolution")}


def _in_line(value: Any, low: str) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    said = {float(n.replace(",", "")) for n in re.findall(r"(?<![\w.])(?:\d[\d,]*(?:\.\d+)?|\.\d+)", low) if n.strip(",")}
    return float(value) in said | {float(n) for w, n in words.NUMBER_WORDS.items() if re.search(r"\b%s\b" % w, low)}


def _stated(given: Any, job: str, line: str) -> dict:
    """The model's values that the line really states."""
    low, out = words.norm(line).lower(), {}
    if not isinstance(given, dict):
        return out
    for name in _FOR.get(job, ()):
        value = given.get("color" if name == "color" else name)
        if name == "resolution":
            pair = (given.get("width"), given.get("height"))
            if all(_in_line(v, low) and v == int(v) for v in pair):
                out[name] = tuple(int(v) for v in pair)
        elif name in ("rim", "upright"):
            if isinstance(value, bool) and re.search(_SAID[name], low):
                out[name] = value
        elif name == "color":
            if isinstance(value, str) and value.lower() in words.COLORS and re.search(r"\b%s\b" % value.lower(), low):
                out["base_color"] = value.lower()
        elif name == "engine":
            if value in ("xpu", "cpu") and re.search(r"\b%s\b" % value, low):
                out[name] = value
        elif name == "name":
            if isinstance(value, str) and re.fullmatch(r"[A-Za-z_]\w*", value) and "_" in value and value in line:
                out[name] = value
        elif _in_line(value, low) or name == "metalness" and value in (0, 1) and re.search(_SAID[name], low):
            out[name] = int(value) if name == "count" else float(value)
    return out


def reading(answer: Any, line: str, world: World, first: "reader.Reading | None" = None) -> "reader.Reading | None":
    """The model's answer as a question for the artist, or None. It can never act."""
    if not isinstance(answer, dict) or answer.get("job") not in SETUPS:
        return None
    job = answer["job"]
    if first is not None and first.action and first.action != job:
        return None                                 # the rules placed it, so their job stands
    if (job == "repair_shader" and not world.faults or job.startswith("cache") and not world.caches
            or job in reader._FILL and not world.recipes or job == "material" and reader.names_a_node(line, world)):
        return None
    text = Text(line)
    text.asked = reader._parts(text)[0].strip() and reader._parts(text)[0] or text.low
    values, asks, options, left = {}, None, (), ()
    if job in reader._FILL:
        values, asks, options = reader._FILL[job](text, world)
        left = text.left()
        values = {**_stated(answer.get("values"), job, line), **values}
    _what, main, place = SETUPS[job]
    for slot, said in ((main, answer.get("thing")), (place, answer.get("place"))):
        if not slot or values.get(slot) is not None:
            continue
        if slot == "prim_path":
            spot = re.fullmatch(r"/(?!obj\b)[A-Za-z_]\w*(?:/\w+)*", str(said or "").strip())
            found = (spot.group(),) if spot and spot.group() in line else ()
        else:
            found = _thing(said, line, slot, world)
        if found:
            if slot == "node" and found[0] not in (world.faults if job == "repair_shader" else world.caches):
                continue
            values[slot] = found[0]
            asks, options = (None, ()) if asks in (slot, "") else (asks, options)
    if job == "scatter_copies" and values.get("object") == values.get("surface"):
        values.pop("object", None)
    if main == "node" and "node" not in values:
        among = tuple(world.faults if job == "repair_shader" else world.caches)
        if len(among) == 1:
            values["node"] = among[0]
        else:
            asks, options = "node", among
    asks = asks or next((s for s in ACTIONS[job].required if values.get(s) is None), None)
    if values.get(asks) is not None:
        asks = None
    return reader.Reading(reader.ASK, job, values, asks, tuple(options) if asks else (), left, "the local model read it")
