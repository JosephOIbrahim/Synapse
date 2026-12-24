"""The switches, the artist's ticket, and the tool text a model would see.

The artist picks a recipe from the panel's list. The local model failed the
choosing test (harness/choosing/README.md), so it is offered recipes only when
``SYNAPSE_RECIPES_BY_MODEL`` is set. The text for that, in the two
shapes the test compares, is written from ``library.FOR_MODEL``. Keep it short:
the seat model has a 16k-token window.
"""
from __future__ import annotations

import copy
import json
import os
import secrets
from typing import Any, Mapping

from ..core.request_scope import SCOPE_ARG
from .contract import Refusal
from .library import FOR_MODEL, RECIPES
from .values import is_node_path, shown

BUILD_TOOL = "synapse_solaris_build_graph"
RECIPE_TOOL = "synapse_build_recipe"
ENV_VAR = "SYNAPSE_SCENE_RECIPES"
MODEL_ENV_VAR = "SYNAPSE_RECIPES_BY_MODEL"
#: The build tool's argument that carries the artist's ticket.
TICKET = "recipe_ticket"
_tickets: set = set()       # issued by the panel's list, each good for one build
_VALUES = {BUILD_TOOL: "recipe_values", RECIPE_TOOL: "values"}
#: When a recipe is the wrong tool: the rules in harness/choosing/README.md, in short.
_ONLY_NEW = ("Only for something new: to change what is already there, set its parameters. "
             "Not for questions, rendering, other renderers, or before a job the artist put first.")
#: Older tools that do part of a recipe's job: the recipe, and how the tool points to it.
_INSTEAD = {"houdini_create_material": ("material", "This does not assign it. For a new material on a prim, use"),
            "synapse_light_by_role": ("light_rig", "For a plain dome, key and fill rig, use")}
_EMPTY = (None, "", [], {}, False)


def _on(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "on")


def enabled() -> bool:
    """On unless the switch says off. The artist starts a setup; a model needs ``by_model``."""
    return os.environ.get(ENV_VAR, "").strip().lower() not in ("0", "false", "off", "no")


def by_model() -> bool:
    """Whether a model may start a recipe itself."""
    return enabled() and _on(os.environ.get(MODEL_ENV_VAR, ""))


def issue_ticket() -> str:
    """One artist's click. A model cannot guess it, so only the list starts a recipe."""
    ticket = secrets.token_hex(16)
    _tickets.add(ticket)
    return ticket


def withdraw(ticket: str) -> None:
    _tickets.discard(ticket)


def admitted(payload: Mapping[str, Any]) -> bool:
    """Whether this call to the build tool may start a recipe. Uses up its ticket."""
    ticket = payload.get(TICKET)
    if isinstance(ticket, str) and ticket in _tickets:
        _tickets.discard(ticket)
        return enabled()
    # A recipe no model has been tested on starts from the artist's list only.
    return by_model() and payload.get("recipe") not in set(RECIPES) - set(FOR_MODEL)


def _slot_text(slot) -> str:
    says = "|".join(slot.choices) + ", " + slot.says if slot.choices else slot.says
    return "%s%s (%s)" % (slot.name, "*" if slot.required else "", says)


def _catalog() -> str:
    lines = ["%s: %s Values: %s." % (r.id, r.summary, ", ".join(map(_slot_text, r.slots)))
             for r in FOR_MODEL.values()]
    return "* = required. Leave out what the artist did not say.\n" + "\n".join(lines)


def extend_build_tool(tool_def: Mapping[str, Any]) -> dict:
    """The build_graph tool with the recipes added. Returns a copy; scatter_instances stays.

    Apply it after the roster is fitted to the model's window: that step
    replaces this tool's text for a small model.
    """
    tool = copy.deepcopy(dict(tool_def))
    properties = tool["input_schema"]["properties"]
    recipe = properties["recipe"]
    if set(FOR_MODEL) <= set(recipe["enum"]):
        return tool
    recipe["enum"] = [*recipe["enum"], *FOR_MODEL]
    if "description" in recipe:     # the short roster for a small window drops it
        recipe["description"] = "scatter_instances: " + recipe["description"] + " Others: see recipe_values."
    properties["recipe_values"] = {"type": "object", "description": _catalog()}
    tool["description"] += (" For a setup in recipe_values, send only recipe, recipe_values and parent: SYNAPSE "
                            "builds after the displayed node and checks it. "
                            + _ONLY_NEW)
    return tool


def offer(tools, own_tool: bool = False) -> list:
    """``tools`` with the recipes in them: in the build tool, or as a tool of their own.

    The older tools that do part of a recipe's job say so. Without that line a
    small model keeps using the tool it already knows.
    """
    where = "%s (recipe %%s)" % (RECIPE_TOOL if own_tool else BUILD_TOOL)
    out = []
    for tool in tools:
        name = tool.get("name")
        if name in _INSTEAD:
            recipe, says = _INSTEAD[name]
            line, text = " %s %s." % (says, where % recipe), tool.get("description", "")
            if not text.endswith(line):         # the panel offers again each turn
                tool = dict(tool, description=text + line)
        if name != BUILD_TOOL:
            if name != RECIPE_TOOL:
                out.append(tool)
        elif own_tool:
            out += [tool, recipe_tool_def()]
        else:
            out.append(extend_build_tool(tool))
    return out


def recipe_tool_def() -> dict:
    return {
        "name": RECIPE_TOOL,
        "description": ("Add one new standard Solaris setup after the displayed node and check it. When the "
                        "artist asks for one of these, use this before any other tool. " + _ONLY_NEW),
        "input_schema": {"type": "object", "properties": {
            "recipe": {"type": "string", "enum": list(FOR_MODEL)},
            "values": {"type": "object", "description": _catalog()},
            "parent": {"type": "string", "description": "LOP network (default /stage)"},
        }, "required": ["recipe"]},
    }


def parse_call(tool_name: str, tool_input: Any) -> "tuple[str, dict, str] | Refusal | None":
    """(recipe id, unchecked values, parent), a Refusal, or None when this is not a recipe call."""
    if tool_name not in _VALUES:
        return None
    own_tool, values_key = tool_name == RECIPE_TOOL, _VALUES[tool_name]
    if not isinstance(tool_input, Mapping):
        return Refusal("call.shape", "The recipe call was not readable.") if own_tool else None
    recipe = tool_input.get("recipe")
    if not own_tool:
        if recipe == "scatter_instances":
            return None
        if _is_empty(recipe) and _is_empty(tool_input.get(values_key)):
            return None
    if not isinstance(recipe, str) or recipe not in RECIPES:
        return Refusal("call.recipe", "There is no recipe called %s." % shown(recipe) if recipe else
                       "The call did not name a recipe.", "Recipes: %s." % ", ".join(RECIPES))
    # An empty extra asks for nothing. Any other one would change the recipe.
    extra = sorted(str(k) for k, v in tool_input.items()
                   if k not in ("recipe", values_key, "parent", SCOPE_ARG, TICKET) and not _is_empty(v))
    if extra:
        return Refusal("call.extras", "A recipe cannot be combined with %s." % ", ".join(extra),
                       "Send only recipe, %s and parent." % values_key)
    values = tool_input.get(values_key)
    if isinstance(values, str) and values.strip():
        try:
            values = json.loads(values)
        except ValueError:
            pass
    if _is_empty(values):
        values = {}
    if not isinstance(values, Mapping):
        return Refusal("call.values", "%s must be a set of named values." % values_key)
    parent = tool_input.get("parent")
    if _is_empty(parent):
        parent = "/stage"
    if not is_node_path(parent):
        return Refusal("call.parent", "parent needs one full network path, such as /stage.")
    return recipe, dict(values), parent


def _is_empty(value: Any) -> bool:
    return any(type(value) is type(empty) and value == empty for empty in _EMPTY)
