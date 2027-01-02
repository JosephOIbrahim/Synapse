"""The tools a small local model is shown for one request.

The short list (``worker_policy.COMPACT_WORKER_TOOLS``) covers setup, materials, light
and layout. The rest of SYNAPSE's tools don't fit beside it, so a request about TOPs or
Copernicus met a model that had never heard of those tools. Here code reads the artist's
last lines, picks one or two topics, and swaps in that topic's few tools. When the text
gets too long, tools the topic doesn't need make room.

It only changes what the model is shown. Every rule on a call still applies, and tools
the panel blocks are not in the full list this picks from. A request with no topic gets
the short list, with the light tool in the place of the layout tool. Pure Python: no hou, no Qt, no model.
"""
from __future__ import annotations

import json
import os
import re

#: Characters of tool text a small window can hold (tests/test_small_roster_text.py).
BUDGET = 12_000
#: Artist lines read, newest first, so "now the same for frame 48" keeps its topic.
LINES = 2

# TOPs, and not the top of a table. "TOPs" counts as it is spelled; "top" and "tops" only beside a word
# about the network or its work.
_WORK = r"(?:net(?:work)?s?|graphs?|contexts?|schedulers?|nodes? in /|cook\w*|jobs?|tasks?|wedg\w*|errors?|fail\w*|stuck|hang\w*|hung|finish\w*|done|runn?\w*|start\w*|percent)"
_FARM = (
    r"(?-i:\bTOPs\b)(?! of\b)", r"(?-i:^(?=.*[a-z]).*(?<!(?i:on ))(?<!(?i:on the ))(?<!(?i:at the ))(?<!(?i:from the ))\bTOPS?\b)(?! of\b)",
    r"\btop (?:net(?:work)?|cook|context|graph|scheduler)s?\b", r"\btops\b(?! of\b)(?=.*\b%s)" % _WORK,
    r"\b(?:in|cook|cancel|start|run|restart|stop|pause|check|kill|debug|use|using|via|with) (?:my |the |our |all )?tops\b(?! of\b)",
    r"/tasks\b", r"\bpdg\b", r"\bwork ?items?\b", r"\btopnet\w*\b", r"\bwedges?\b")
_TOPICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("|".join(_FARM),
     ("tops_diagnose", "tops_pipeline_status", "tops_get_work_items", "tops_get_cook_stats", "tops_cancel_cook", "tops_dirty_node")),
    # SYNAPSE's own Copernicus builds: the build and the network it goes in, before the general
    # tools. Pixel sort and reaction-diffusion aren't here: their tools write a placeholder kernel.
    *((r"^(?=.*(?:\bcops\b(?!')|\bcopernicus\b|\bcopnets?\b|\bcop[ -](?:net(?:work)?|node|context)s?\b))(?=.*(?:%s))" % words, (tool, "cops_create_network"))
      for words, tool in (
          (r"\bgrowth\b|\bdla\b", "cops_growth_propagation"), (r"\bstamps?\b", "cops_stamp_scatter"),
          (r"\bstyli[sz]|\btoon\b|\bposteri[sz]e|\brisograph\b", "cops_stylize"),
          (r"\bwet ?maps?\b", "cops_wetmap"), (r"\bnoise\b", "cops_procedural_texture"))),
    (r"\bcops?\b|\bcopernicus\b|\bcopnets?\b",
     ("cops_create_node", "cops_connect", "cops_read_layer_info", "cops_to_materialx", "cops_procedural_texture")),
    (r"\bkey ?fram\w*\b|\bset (?:a )?keys?\b|\banimat(?:e|ed|ing)\b", ("houdini_set_keyframe",)),
    (r"\bvariants?\b|\bvariant sets?\b", ("houdini_manage_variant_set", "houdini_reference_usd")),
    (r"\bpayloads?\b|\bsublayers?\b|\b\w+\.usd[acz]?\b|\b(?:reference|import|bring|load)\b.*\busd\b|\busd (?:file|asset)s?\b",
     ("houdini_reference_usd",)),
    (r"\blight[- ]?link\w*\b|\bcollections?\b|\b(?:only|don't|not) light\b|\bexclude\b.*\blights?\b|\blights?\b.*\b(?:exclude|only affect|ignore)\b",
     ("houdini_configure_light_linking", "houdini_manage_collection")),
    (r"\b(?:usd )?(?:attributes?|primvars?)\b.*\b(?:prims?|usd|stage)\b|\b(?:usd|prims?|stage)\b.*\b(?:attributes?|primvars?|purpose|kind|instanceable)\b",
     ("houdini_get_usd_attribute", "houdini_set_usd_attribute", "houdini_modify_usd_prim")),
    (r"\b(?:which|list|find|every|all|how many) (?:the |of the )?(?:\w+ )?prims?\b", ("houdini_query_prims",)),
    (r"\btexture maps?\b|\btextured\b|\b(?:albedo|diffuse|normal|roughness|displacement) (?:map|texture)s?\b|\b\w+\.(?:exr|png|tex|tx|jpe?g|tiff?|rat)\b",
     ("houdini_create_textured_material",)),
    (r"\bready (?:to|for) (?:a )?(?:render|farm)\w*\b|\brender[- ]?ready\b|\bpre-?flight\b", ("synapse_assess_render_ready", "synapse_validate_ordering")),
    (r"\b(?:black|bad|broken|nan|clipped) (?:frames?|pixels?)\b|\b(?:check|validate) (?:the |this |my )?(?:rendered )?(?:frame|render|image)s?\b",
     ("synapse_validate_frame",)),
    (r"\b(?:render|image|pixel) (?:settings?|samples?|resolution)\b|\bdenois\w*\b", ("houdini_render_settings",)),
    (r"\b(?:should|worth|where|what).*\bcach(?:e|ing)\b|\bslow (?:cook|sim|network)\w*\b", ("synapse_assess_cache",)),
    (r"\bexplod\w*\b.*\b(?:rig|control|apex)\b|\b(?:rig|control|apex)\b.*\bexplod\w*\b", ("synapse_add_explode_control",)),
    (r"\bhdas?\b|\bdigital assets?\b", ("houdini_hda_list",)),
    (r"\b(?:remember|note|write down|make a note)\b", ("synapse_add_memory",)),
    (r"\bwhat(?:'s| is| am i| are we)? ?(?:looking|look|seeing|see|viewport|in the view\w*)\b|\bviewport\b", ("houdini_capture_viewport",)),
)
#: What makes room, first to go first. The first one is a fifth of the whole list.
_ROOM = ("synapse_solaris_build_graph", "houdini_layout_network", "houdini_create_material", "synapse_light_by_role")
#: The same when the line asks for more than a camera or a light: the graph builder goes last then.
_ROOM_FOR_MORE = ("houdini_layout_network", "houdini_create_material", "synapse_light_by_role", "synapse_solaris_build_graph")
_CAMERA_TOOL, _LIGHT_TOOL, _LAYOUT_TOOL = "synapse_place_camera", "synapse_place_light", "houdini_layout_network"
# A camera, or a picture that is to be framed. "frame 48" and "the next frame" are about time.
_FRAMING = re.compile(
    r"\b(?:cameras?|cams?|re-?fram(?:e|ed|ing)|framing|close[- ]?up|(?:low|high|wide|dutch)[- ]angle|(?:wide|tight|hero|establishing|medium) shot)\b"
    r"|\bframe (?:the|this|that|it|my|up|both|all)\b|\b(?:in|out of|into) (?:the )?(?:frame|shot)\b|\bshot of\b", re.I)
#: A light of the sky, by its time of day, asked for and not remarked on.
_DAYLIGHT = re.compile(
    r"\b(?:light|lit|lighting|make|give|add|set|put|want|need|like|as)\b.*\b(?:late afternoon|afternoon|golden hour|magic hour|sunset|sunrise|sunny|noon|midday|"
    r"dusk|dawn|twilight|overcast|cloudy|rainy|stormy|moonlight|moonlit|sunlit|morning|evening|blue hour|night|outdoors?|daylight|sunlight)\b", re.I)
# The next two are wide: words that often ask for a camera or a light. The tool is shown then, and the model decides.
#: "Point it at the rock", "the chair instead": the picture gets another subject, and no camera is named.
_AIMING = re.compile(
    r"\b(?:look\w*|point\w*|aim\w*|turn\w*|swing|swung|pan\w*|tilt\w*|dolly|crane|orbit|zoom\w*|focus\w*)\b(?: (?!on\b|off\b)[\w-]+){0,2}? (?:at|to|onto|over|toward|towards|round|around|in on|up|down)\b"
    r"|\b(?:center|centre|face|facing)\b|\b(?:subject|view|viewpoint|angle|composition|picture)\b|\b(?:see|show|shows|showing|get|got) (?:me |us )?(?:the |my |this |that )\w+|\binstead\b", re.I)
_A_LIGHT = re.compile(
    r"\b(?:an?|some|another|one|more|extra|new|couple|two|need|want|add|needs)\b(?: [\w-]+){0,4}? (?:\w*light(?:s|ing)?|softbox\w*|lamps?|hdris?|dome|sky|skies|sun|moon|fill|rim|kicker|key|bounce|spots?|glow|illumination)\b", re.I)

#: Work of the tools that would make room for a tool shown by those wide words.
_THEIR_WORK = re.compile(r"\b(?:tid(?:y|ied)|lay ?out|laid out|arrange\w*|organi[sz]e\w*|clean(?:ed)? up|untangle|materials?|shaders?|mtlx|materialx)\b", re.I)

#: A whole rig is the work of another tool: three roles, or "a three-point rig". "Add a rim to the rig" is one light.
_ROLES = re.compile(r"\b(?:key|fill|rim|dome|back ?light|kicker)\b", re.I)
_A_RIG = re.compile(r"\b(?:three|3|two|2|four|4)[- ]?point\b|\b(?<!to )(?<!in )(?:an?|full|whole|complete|basic|new|studio|light|lighting) (?:[\w-]+ ){0,2}(?:rig|light(?:ing)? setup)\b", re.I)
_TIDYING = re.compile(r"\b(?:tid(?:y|ied|ying)|lay ?out|laid out|lay (?:it|them|this|everything|the \w+) out|arrang\w*|organi[sz]\w*|clean\w* up|untangl\w*|straighten\w*|spread|align\w*|messy?|readable|neat\w*)\b", re.I)


def _whole_rig(line: str) -> bool:
    return bool(_A_RIG.search(line)) or len({role.lower() for role in _ROLES.findall(line)}) > 2


def placing(line: str) -> tuple[str, ...]:
    """The tools that place a camera or a light, when the line asks for one."""
    from synapse.panel import one_thing
    try:
        new = {kind for clause in one_thing._clauses(one_thing._plain(line)) for kind, _said in one_thing._new_things(clause)}
    except (IndexError, TypeError):
        new = set()
    return ((_CAMERA_TOOL,) if one_thing.CAMERA in new or _FRAMING.search(line) else ()) + (
        (_LIGHT_TOOL,) if one_thing.LIGHT in new or _DAYLIGHT.search(line) else ())


def perhaps_placing(line: str) -> tuple[str, ...]:
    """The same by wider words. The graph builder keeps its place beside them."""
    if _THEIR_WORK.search(line) or _whole_rig(line):
        return ()
    return ((_CAMERA_TOOL,) if _AIMING.search(line) else ()) + ((_LIGHT_TOOL,) if _A_LIGHT.search(line) else ())


def _light_by_default(line: str) -> bool:
    """The light tool is shown unless the line is plainly about something else. Two lists of wordings each
    missed a quarter of what other people wrote, and a light that isn't made with it comes out wrong."""
    return not (_TIDYING.search(line) or _LAYOUT_TOOL in line or _whole_rig(line) or placing(line) == (_CAMERA_TOOL,) and _new_camera(line))


def _new_camera(line: str) -> bool:
    from synapse.panel import one_thing
    return one_thing.one(line) == one_thing.CAMERA


def enabled() -> bool:
    return os.environ.get("SYNAPSE_TURN_TOOLS", "1").strip() != "0"


def wanted(lines, known=()) -> tuple[str, ...]:
    """Tool names the newest topic calls for. An older line counts only if newer ones have none.

    A line that spells a tool of ``known`` gets that tool: the Commands list's own rows do
    ("Use the `tops_cancel_cook` tool."), and no topic word would match inside such a name.
    """
    for line in lines:
        names = [n for n in re.findall(r"\w+", line) if n in known]
        names += [n for pattern, tools in _TOPICS if re.search(pattern, line, re.I) for n in tools]
        names += placing(line)
        if names:
            return tuple(dict.fromkeys(names))
    return ()


def artist_lines(messages) -> list[str]:
    """The artist's own newest lines, without tool results or the attached-file note."""
    out = []
    for message in reversed(messages or ()):
        content = message.get("content") if isinstance(message, dict) and message.get("role") == "user" else None
        if isinstance(content, str) and content.strip():
            out.append(re.sub(r"\A\[Context: [^\n]*\]\n", "", content))
            if len(out) == LINES:
                break
    return out


def fit(full, short, messages) -> list:
    """``short`` with the topic's tools added at the end, inside ``BUDGET``."""
    from synapse.panel.worker_policy import _small_window_text
    have = {t.get("name") for t in short}
    known = {t.get("name") for t in full} - {None}
    names = wanted(artist_lines(messages), known) if enabled() else ()
    newest = artist_lines(messages)[:1]
    wide = [n for line in newest for n in perhaps_placing(line) if n not in names] if enabled() else []
    light = [t for t in full if t.get("name") == _LIGHT_TOOL and enabled() and _LIGHT_TOOL not in have
             and newest and _light_by_default(newest[0])]
    kept, size = list(short), lambda tools: len(json.dumps(tools))
    from synapse.panel import one_thing
    if {_CAMERA_TOOL, _LIGHT_TOOL} & set(names):
        names = tuple(dict.fromkeys((*names, *wide, *(t["name"] for t in light))))
        room = _ROOM_FOR_MORE if wide or any(
            one_thing._RENDER.search(line.lower()) or one_thing._several_kinds(line) for line in newest) else _ROOM
    else:
        if light:                                       # in the place of the layout tool, which is the larger one
            kept = [_small_window_text(light[0]) if t.get("name") == _LAYOUT_TOOL else t for t in kept]
        if names:                                       # a topic of its own, such as TOPs, keeps its room
            room = (_ROOM[0], _LIGHT_TOOL, *_ROOM[1:])
        else:
            names, room = tuple(n for n in wide if n not in [t.get("name") for t in kept]), ("synapse_light_by_role", *_ROOM_FOR_MORE)
    extra = [_small_window_text(t) for name in names for t in full if t.get("name") == name and name not in have]
    if not extra:
        return kept if light else short
    for name in room:
        if size(kept + extra) <= BUDGET:
            break
        kept = [t for t in kept if t.get("name") != name]
    while extra and size(kept + extra) > BUDGET:
        extra.pop()
    return kept + extra if extra else short
