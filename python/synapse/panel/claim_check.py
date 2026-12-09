"""Flag a final answer that claims scene changes no tool call made.

Live turn, 2026-12-08 ("Step 1b"): the worker's answer said "Deleted the old
nodes" and no delete had run -- delete_node was not on its roster. The artist
reads the answer, not the tool log, so the claim stood.

This check reads the final text for first-person past-tense claims of three
actions and asks whether any SUCCESSFUL call in the same request could have
done each one. A claim with no backing call gets a short note under the
answer. It never blocks, never edits the model's text, and only knows the
tools listed in ``BACKING_TOOLS``: an unknown tool that could have done the
work counts as backing (the check stays quiet rather than wrong).
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

# Action -> tools whose success can back the claim. A tool absent from every
# list (a recipe, execute_python, a batch) backs all three: it can do anything.
BACKING_TOOLS: Dict[str, frozenset] = {
    "delete": frozenset({"houdini_delete_node"}),
    "create": frozenset({
        "houdini_create_node", "synapse_solaris_build_graph",
        "houdini_create_material", "houdini_create_textured_material",
        "houdini_create_usd_prim", "houdini_create_point_instancer",
        "synapse_solaris_assemble_chain", "synapse_solaris_scene_template",
        "synapse_light_by_role", "synapse_add_explode_control",
        "synapse_instantiate_graph", "cops_create_node", "cops_create_network",
    }),
    "connect": frozenset({
        "houdini_connect_nodes", "synapse_solaris_build_graph",
        "houdini_create_node", "synapse_solaris_assemble_chain",
        "synapse_instantiate_graph", "cops_connect",
    }),
}

# Tools that change nothing in the scene: their success backs no claim.
READ_ONLY_PREFIXES = ("synapse_inspect", "synapse_recall", "synapse_search",
                      "synapse_decide", "synapse_scout", "synapse_knowledge",
                      "synapse_memory_query", "houdini_get_", "houdini_query",
                      "houdini_scene_info", "houdini_stage_info",
                      "houdini_read_material", "houdini_network_explain",
                      "houdini_capture_viewport", "houdini_get_selection")
# The tool gateway (tool_gateway.py). synapse_find_tool only lists tools.
# synapse_call_tool is recorded under the inner tool it ran
# (tool_gateway.ledger_name); under its own name it ran nothing. Neither
# backs a claim, so "I deleted X" after a gateway call is still checked.
NO_BACKING_TOOLS = frozenset({"synapse_find_tool", "synapse_call_tool"})
# Tools that change the scene but cannot delete, create or connect.
NARROW_TOOLS = frozenset({"houdini_set_parm", "houdini_set_keyframe",
                          "houdini_layout_network", "houdini_assign_material",
                          "houdini_undo", "houdini_redo",
                          "houdini_configure_light_linking",
                          "houdini_set_usd_attribute"})

# First-person claims only: "I deleted", "I've wired", or a sentence or
# bullet that starts with the verb ("Deleted the old nodes."). "the box you
# created" is not a claim, and neither is "I could not delete it".
_LEAD = (r"(?:\bI(?:'ve| have)?\s+(?:also\s+|then\s+|just\s+)?"
         r"|(?:^|[.!?:]\s+|^\s*[-*]\s+))")
_CLAIMS = {
    "delete": re.compile(_LEAD + r"(?:deleted|removed)\b", re.I | re.M),
    "create": re.compile(_LEAD + r"(?:created|added|built)\b", re.I | re.M),
    "connect": re.compile(_LEAD + r"(?:connected|wired)\b", re.I | re.M),
}


def _claimed(text: str) -> List[str]:
    return [action for action, pattern in _CLAIMS.items()
            if pattern.search(text or "")]


def _could_back(action: str, tool: str) -> bool:
    if not isinstance(tool, str):
        return False
    if tool in NO_BACKING_TOOLS:
        return False
    if tool in BACKING_TOOLS[action]:
        return True
    if tool.startswith(READ_ONLY_PREFIXES) or tool in NARROW_TOOLS:
        return False
    # Known to another action only: cannot back this one.
    if any(tool in tools for tools in BACKING_TOOLS.values()):
        return False
    return True   # unknown tool: could have done it, stay quiet


def unbacked_claims(text: str, succeeded_tools: Iterable[str]) -> List[str]:
    """The actions ``text`` claims that no tool in ``succeeded_tools`` backs."""
    tools = [t for t in succeeded_tools or () if isinstance(t, str)]
    return [action for action in _claimed(text)
            if not any(_could_back(action, tool) for tool in tools)]


_WORDS = {"delete": "deleted", "create": "created", "connect": "connected"}


def claim_note(actions: List[str]) -> Optional[str]:
    """The line shown under the answer for unbacked claims, or None."""
    if not actions:
        return None
    words = " or ".join(_WORDS[a] for a in actions)
    return ("\n\nCheck: the reply above says nodes were %s, but no tool call "
            "in this request did that. Look at the network before relying on "
            "it." % words)
