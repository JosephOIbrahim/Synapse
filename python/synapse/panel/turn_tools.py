"""The tools a small local model is shown for one request.

The short list (``worker_policy.COMPACT_WORKER_TOOLS``) covers setup, materials, light
and layout. The rest of SYNAPSE's tools don't fit beside it, so a request about TOPs or
Copernicus met a model that had never heard of those tools. Here code reads the artist's
last lines, picks one or two topics, and swaps in that topic's few tools. When the text
gets too long, tools the topic doesn't need make room.

It only changes what the model is shown. Every rule on a call still applies, and tools
the panel blocks are not in the full list this picks from. A request with no topic gets
exactly the same list as before. Pure Python: no hou, no Qt, no model.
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
    extra = [t for name in names for t in full if t.get("name") == name and name not in have]
    if not extra:
        return short
    kept, size = list(short), lambda tools: len(json.dumps(tools))
    extra = [_small_window_text(t) for t in extra]
    for name in _ROOM:
        if size(kept + extra) <= BUDGET:
            break
        kept = [t for t in kept if t.get("name") != name]
    while extra and size(kept + extra) > BUDGET:
        extra.pop()
    return kept + extra if extra else short
