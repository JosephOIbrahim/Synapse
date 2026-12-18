"""Tool gateway: reach every permitted SYNAPSE tool from the short roster.

A model with a small context window is shown only the short roster
(``worker_policy.COMPACT_WORKER_TOOLS``), because every schema does not fit.
Two small tools with fixed schemas reach the rest without adding their
schemas to the prompt:

* ``synapse_find_tool(query)`` lists up to five tools the panel worker may
  call now, each with one usage line and its arguments.
* ``synapse_call_tool(name, args)`` calls one by name.

The gateway grants nothing. ``synapse_call_tool`` builds the block a direct
call would have sent and hands it back to the worker's own dispatch,
``ClaudeWorker._execute_tool_block``, with the inner tool's name. Every check
a direct call meets runs again on that name: the worker policy and its
allowlist ceiling (``worker_policy.is_tool_allowed_for_worker``), the mode
(strict, standard, demo, proposal), the request record for deletes, the retry
breaker, and everything past the worker on the in-Houdini side. A call the
worker would refuse directly is refused here with the same result. A call
from the gateway to the gateway is refused.

The short roster already did not grant anything: it narrows what the model
is SHOWN. A tool left out of it was still callable by name. The gateway only
tells the model the name.

The worker reaches this module through one hook at the top of
``_execute_tool_block`` (``intercept``). The short roster advertises the two
tools only when the setting SYNAPSE_WORKER_TOOL_GATEWAY is on
(``worker_policy.gateway_advertised``): off by default, because the
16,384-token roster has no room for their schemas. Without the hook
the gateway is not advertised, and a call to it is refused by the worker
policy as an unknown tool (``is_tool_allowed_for_worker`` does not know the
gateway names; the hook asks ``is_gateway_allowed_for_worker``).

Pure Python. No hou, no Qt, no network, no model call.
"""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy

from synapse.core import manual_history
from synapse.panel.worker_policy import (
    GATEWAY_TOOLS,
    denial_tool_result,
    is_gateway_allowed_for_worker,
    is_tool_allowed_for_worker,
)

FIND_TOOL = "synapse_find_tool"
CALL_TOOL = "synapse_call_tool"
if frozenset((FIND_TOOL, CALL_TOOL)) != GATEWAY_TOOLS:  # pragma: no cover
    raise ImportError("worker_policy.GATEWAY_TOOLS does not name the gateway tools")

logger = logging.getLogger(__name__)

#: Results ``synapse_find_tool`` returns at most.
MAX_RESULTS = 5
#: Characters of a tool's description kept for its usage line.
USAGE_CHARS = 110
#: Optional argument names listed after the required ones.
MAX_OPTIONAL = 4
#: Longest ``args`` string read as JSON. Longer is refused unread.
MAX_ARGS_CHARS = 20_000

# Fixed schemas. They never change between rounds, so the prompt prefix the
# model sees stays byte-identical (a cache hit on servers that keep one).
_FIND_DEF = {
    "name": FIND_TOOL,
    "description": (
        "Find a SYNAPSE tool that is not in your tool list. Returns up to 5 "
        "tools you may use, each with what it does and its arguments. Run "
        "one with synapse_call_tool."),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string",
                      "description": "What the tool should do, in a few words."},
        },
        "required": ["query"],
    },
}
_CALL_DEF = {
    "name": CALL_TOOL,
    "description": (
        "Run a tool that synapse_find_tool found. The same permission checks "
        "as a direct call apply: a refused tool stays refused."),
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "The tool name."},
            "args": {"type": "object", "description": "The tool's arguments."},
        },
        "required": ["name", "args"],
    },
}

_STOP_WORDS = frozenset((
    "a", "an", "and", "the", "to", "of", "in", "on", "for", "with", "by", "at",
    "is", "it", "me", "my", "this", "that", "or", "from", "into", "tool", "tools",
    "synapse", "houdini", "use", "do", "make", "get", "set", "some", "all",
))


def gateway_tool_definitions() -> list[dict]:
    """The two gateway tools, as the worker advertises them. Fresh copies."""
    return [deepcopy(_FIND_DEF), deepcopy(_CALL_DEF)]


def is_gateway_tool(tool_name) -> bool:
    return tool_name in GATEWAY_TOOLS


# ---------------------------------------------------------------------------
# synapse_find_tool
# ---------------------------------------------------------------------------

def _words(text) -> list:
    return [w for w in re.findall(r"[a-z0-9]+", str(text or "").lower())
            if len(w) > 1 and w not in _STOP_WORDS]


def _type_of(spec) -> str:
    if not isinstance(spec, dict):
        return "any"
    kind = spec.get("type")
    if isinstance(kind, list):
        kind = "|".join(str(k) for k in kind)
    if not kind:
        kind = "enum" if "enum" in spec else "any"
    return str(kind)


def args_summary(schema) -> str:
    """``required: a (string), b (object); optional: c, d, +3``."""
    if not isinstance(schema, dict):
        return "no arguments"
    props = schema.get("properties") or {}
    if not isinstance(props, dict):
        props = {}
    required = [r for r in schema.get("required") or () if isinstance(r, str)]
    parts = []
    if required:
        parts.append("required: " + ", ".join(
            "%s (%s)" % (name, _type_of(props.get(name))) for name in required))
    optional = [name for name in props if name not in required]
    if optional:
        shown = optional[:MAX_OPTIONAL]
        more = len(optional) - len(shown)
        parts.append("optional: " + ", ".join(shown) + (", +%d" % more if more else ""))
    return "; ".join(parts) or "no arguments"


def usage_line(description) -> str:
    """The description's first sentence, cut to USAGE_CHARS."""
    text = " ".join(str(description or "").split())
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    if len(first) > USAGE_CHARS:
        first = first[:USAGE_CHARS - 3].rstrip() + "..."
    return first


def searchable_tools(*, hidden=()) -> list[dict]:
    """Every tool the panel worker may call now, as the worker would see it.

    The worker roster for the current mode and allowlist
    (``tool_bridge.get_anthropic_tools_for_worker``), kept only where
    ``is_tool_allowed_for_worker`` allows it without a request record. A
    request-scoped tool (delete) and every denied tool are left out. The
    gateway tools are left out, and so are ``hidden`` names (a tool the
    worker took off the roster for this model, such as a capture for a model
    that cannot see)."""
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    hidden = set(hidden or ())
    return [tool for tool in get_anthropic_tools_for_worker()
            if tool.get("name") not in GATEWAY_TOOLS
            and tool.get("name") not in hidden
            and is_tool_allowed_for_worker(tool.get("name", ""))[0]]


def find_tools(query, *, hidden=(), limit=MAX_RESULTS) -> list[dict]:
    """Up to ``limit`` permitted tools for ``query``, best first.

    Each entry: ``name``, ``usage`` (one line), ``args`` (summary). A word of
    the query found in the tool name scores 3, in its description 1; an
    exact name scores first. Ties keep registry order."""
    words = _words(query)
    wanted = str(query or "").strip().lower()
    scored = []
    for order, tool in enumerate(searchable_tools(hidden=hidden)):
        name = tool.get("name", "")
        if name == wanted:
            score = 1000
        else:
            name_words = set(_words(name.replace("_", " ")))
            desc_words = set(_words(tool.get("description")))
            score = sum(3 if w in name_words else 1 if w in desc_words else 0
                        for w in words)
        if score > 0:
            scored.append((-score, order, tool))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [{"name": tool["name"],
             "usage": usage_line(tool.get("description")),
             "args": args_summary(tool.get("input_schema"))}
            for _score, _order, tool in scored[:limit]]


def find_result_text(query, *, hidden=()) -> tuple[str, bool]:
    """(text the model reads, is_error)."""
    if not _words(query) and not str(query or "").strip():
        return ("Say in a few words what the tool should do, for example "
                "'read a USD attribute' or 'list work items'."), True
    found = find_tools(query, hidden=hidden)
    if not found:
        return ("No tool you may use matches %r. Try other words, or tell "
                "the artist this is not available here." % str(query)[:80]), False
    lines = ["%s: %s | %s" % (f["name"], f["usage"], f["args"]) for f in found]
    lines.append("Run one with synapse_call_tool(name, args).")
    return "\n".join(lines), False


# ---------------------------------------------------------------------------
# The worker hook
# ---------------------------------------------------------------------------

def _hidden_for(worker) -> tuple:
    """Names the worker took off this model's roster for a capability, not
    for size: the viewport capture for a model that cannot see."""
    try:
        probe = [{"name": "houdini_capture_viewport"}]
        if not worker._drop_capture_if_blind(probe):
            return ("houdini_capture_viewport",)
    except Exception as exc:  # noqa: BLE001 -- unknown: hide nothing extra
        logger.debug("gateway capture check skipped: %s", exc)
    return ()


def _error(tool_use_id, text) -> dict:
    return {"type": "tool_result", "tool_use_id": tool_use_id,
            "content": text, "is_error": True}


def _parse_args(raw):
    """The inner call's arguments as a dict, or None. A small model often
    sends the object as a JSON string; that is read, nothing else is."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        if len(raw) > MAX_ARGS_CHARS:
            return None
        try:
            value = json.loads(raw) if raw.strip() else {}
        except Exception as exc:  # noqa: BLE001 -- ValueError, RecursionError, ...
            logger.debug("gateway args not read as JSON: %s", type(exc).__name__)
            return None
        return value if isinstance(value, dict) else None
    return None


def ledger_name(worker, block):
    """The tool name the turn ledger (and so the claim check) records for
    ``block``, read right after the worker dispatched it.

    For synapse_call_tool: the inner tool it handed to the worker's dispatch,
    so a claim such as "I deleted X" is checked against the tool that ran.
    When no inner call was dispatched (refused before it), the gateway name
    itself, which backs no claim (claim_check.NO_BACKING_TOOLS). Every other
    block: its own name."""
    name = block.get("name") if isinstance(block, dict) else None
    if name == CALL_TOOL:
        inner = getattr(worker, "_gateway_inner_name", None)
        if isinstance(inner, str) and inner:
            return inner
    return name


def intercept(worker, block) -> dict | None:
    """The worker hook. None for any tool that is not a gateway tool (the
    worker carries on as before); else the tool_result for the gateway call.

    Placed as the first statement of ``ClaudeWorker._execute_tool_block``::

        gateway_result = tool_gateway.intercept(self, block)
        if gateway_result is not None:
            return gateway_result
    """
    name = block.get("name") if isinstance(block, dict) else None
    if not is_gateway_tool(name):
        return None
    return handle_gateway_block(worker, block)


def handle_gateway_block(worker, block) -> dict:
    """The tool_result for one gateway block. An error inside the gateway
    comes back as an error result and never ends the turn; only the inner
    call (the worker's own dispatch) behaves as a direct call does."""
    tool_use_id = block.get("id", "") if isinstance(block, dict) else ""
    worker._gateway_inner_name = None
    try:
        prepared = _prepare(worker, block)
    except Exception:  # noqa: BLE001 -- the gateway's own failure, nothing ran
        logger.warning("tool gateway failed before dispatch; nothing ran",
                       exc_info=True)
        return _error(tool_use_id, "The tool gateway could not handle this "
                      "request. Nothing was run. Try again with other words, "
                      "or use a tool from your list.")
    if prepared.get("type") == "tool_result":
        return prepared
    # Re-enter the worker's own dispatch with the inner tool's name: every
    # check a direct call meets runs on it, in the same order.
    worker._gateway_inner_name = prepared["name"]
    worker._gateway_depth = getattr(worker, "_gateway_depth", 0) + 1
    try:
        return worker._execute_tool_block(prepared)
    finally:
        worker._gateway_depth -= 1


def _prepare(worker, block) -> dict:
    """A finished tool_result, or the inner tool_use block to dispatch."""
    tool_use_id = block.get("id", "")
    tool_name = block.get("name")
    tool_input = block.get("input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    status = getattr(worker, "tool_status", None)

    def _emit(state, text):
        try:
            if status is not None:
                status.emit(tool_name, state, str(text)[:120])
        except Exception as exc:  # noqa: BLE001 -- status is display only
            logger.debug("gateway status not shown: %s", exc)

    # The outer policy can stop the call before worker re-entry. Recognize
    # the same bounded arguments here so that refusal still holds the turn.
    inner_args = None
    if tool_name == CALL_TOOL:
        inner_args = _parse_args(tool_input.get("args"))
        if manual_history.includes_history(tool_input.get("name"), inner_args):
            worker._history_held = True

    def _deny(reason):
        if getattr(worker, "_history_held", False) is True:
            _emit("error", manual_history.STOP)
            return manual_history.refusal_result(tool_use_id, reason)
        _emit("error", reason)
        return denial_tool_result(tool_use_id, tool_name, reason)

    # A gateway call made by the gateway is refused, whatever its arguments.
    if getattr(worker, "_gateway_depth", 0):
        return _deny("the tool gateway cannot call itself")

    # The gateway tool itself meets the worker policy: the allowlist ceiling
    # applies, and demo and proposal modes refuse it.
    if getattr(worker, "_enforce_worker_policy", True):
        allowed, reason = is_gateway_allowed_for_worker(tool_name)
        if not allowed:
            return _deny(reason)

    if tool_name == FIND_TOOL:
        text, is_error = find_result_text(tool_input.get("query"),
                                          hidden=_hidden_for(worker))
        _emit("error" if is_error else "done", text.split("\n", 1)[0])
        return {"type": "tool_result", "tool_use_id": tool_use_id,
                "content": text, "is_error": is_error}

    # synapse_call_tool
    inner_name = tool_input.get("name")
    if not isinstance(inner_name, str) or not inner_name.strip():
        _emit("error", "no tool name")
        return _error(tool_use_id, "Give the tool name, as synapse_find_tool listed it.")
    inner_name = inner_name.strip()
    if is_gateway_tool(inner_name):
        reason = "the tool gateway cannot call itself"
        _emit("error", reason)
        return denial_tool_result(tool_use_id, inner_name, reason)
    if inner_args is None:
        if getattr(worker, "_history_held", False) is True:
            _emit("error", manual_history.STOP)
            return manual_history.refusal_result(tool_use_id)
        _emit("error", "args is not an object")
        return _error(tool_use_id,
                      "args must be an object of the tool's arguments, "
                      "for example {\"node\": \"/obj/geo1\"}. Nothing was run.")
    return {"type": "tool_use", "id": tool_use_id,
            "name": inner_name, "input": inner_args}
