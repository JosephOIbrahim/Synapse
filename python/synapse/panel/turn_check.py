"""A deterministic self-check record of one panel turn (no model calls).

The worker builds it once, at turn end, beside the ledger row
(``ClaudeWorker._conversation_loop``'s ``finally``). It is stored on the worker
as ``last_turn_check`` and in the ledger row under ``"turn_check"``. It is read
from what the turn left behind -- the request's calls in the history, the
request record of created nodes, the ledger row and the final text -- and
never asks a model anything.

Shape (``version`` 1)::

    {"version": 1,
     "state": "changed" | "unchanged" | "failed" | "stopped",
     "stop_reason": "" | "artist" | "no_progress" | "cut" | "rounds_cap"
                    | "time_cap" | "token_cap" | "error",
     "made": [created node paths still in the request record],
     "changed": [node paths of successful changing calls, in call order],
     "set": [{"node", "parm", "value"}],   # first SET_CAP, in call order
     "failed": [{"tool", "node", "why"}],
     "unbacked": claim_check.reply_findings(reply_text, messages) or {},
     "source": "calls"}

State rule, first match wins:

1. ``stopped`` when the turn did not end with the model's own final answer
   (ledger ``outcome`` ``completed`` is the only ending that did). The
   ledger row's ``outcome`` and ``cap`` (claude_worker._conversation_loop)
   map to ``stop_reason``:

   =====================================  ===============
   ledger row                             ``stop_reason``
   =====================================  ===============
   outcome ``stopped`` (the artist        ``artist``
   halted it; run_turns saw _abort)
   outcome ``no_progress``,               ``cut``
   ``no_progress.reason == "cut"``
   (rounds made only of cut calls)
   outcome ``no_progress``, any other     ``no_progress``
   reason
   outcome ``truncated`` (the reply hit   ``cut``
   its token limit: a tool call was cut,
   or nothing was shown)
   outcome ``cap_hit``, cap ``"rounds"``  ``rounds_cap``
   (or no cap recorded: the loop ran
   out of rounds)
   outcome ``cap_hit``, cap ``"time"``    ``time_cap``
   outcome ``cap_hit``, cap ``"tokens"``  ``token_cap``
   outcome ``error`` (a raise ended the   ``error``
   turn: model server down, an
   exception; also the row's default),
   or any outcome not listed here
   =====================================  ===============

   A ``cap_hit`` row is stopped whether the last round closed in words
   (``wrap_up`` "closed") or the model answered because the budget ran out
   (``wrap_up`` "answered"): the cap, not the model, ended the turn.
   ``made``, ``changed``, ``set`` and ``failed`` are filled in for a
   stopped turn as for any other.
2. ``failed`` when the last scene-changing call of the request failed.
3. ``changed`` when ``made`` or ``changed`` is non-empty.
4. ``unchanged``.

``build_turn_check`` never raises: on input it cannot read it returns the
record with empty lists.
"""

from __future__ import annotations

import logging
from typing import Dict, List

logger = logging.getLogger(__name__)

VERSION = 1
#: Entries kept in "set".
SET_CAP = 50
#: Characters of an error kept in "failed"[].why.
WHY_CHARS = 120

#: Tools whose SUCCESS puts a node in "changed". The node each one changes:
#:
#: - ``houdini_set_parm``: the result's ``node`` (else the input's ``node``),
#:   for the parm, ``parms`` and ``flags`` forms alike.
#: - ``houdini_set_keyframe``: the result's ``node`` (else the input's).
#: - ``houdini_connect_nodes``, ``cops_connect``: the ``target`` (the node
#:   whose input changed), from the result, else the input.
#: - ``houdini_assign_material``: the assign LOP the call made, the result's
#:   ``node_path`` (the input's ``node`` is only the LOP it wires after), else
#:   the input's ``node``.
CHANGED_TOOLS = frozenset({
    "houdini_set_parm", "houdini_set_keyframe",
    "houdini_connect_nodes", "cops_connect",
    "houdini_assign_material",
})
#: Tools whose SUCCESS adds entries to "set".
SET_TOOLS = frozenset({"houdini_set_parm"})

_CHANGED_KEYS = {
    "houdini_connect_nodes": ("target",),
    "cops_connect": ("target",),
    "houdini_assign_material": ("node_path", "node"),
}
#: Input keys that name the node a failed call was about.
_FAILED_NODE_KEYS = ("node", "path", "node_path")

_STOP_OUTCOMES = {"stopped": "artist", "truncated": "cut", "error": "error"}
_CAP_REASONS = {"rounds": "rounds_cap", "time": "time_cap", "tokens": "token_cap",
                None: "rounds_cap"}


def _empty(stop_reason: str = "") -> Dict:
    return {"version": VERSION, "state": "unchanged", "stop_reason": stop_reason,
            "made": [], "changed": [], "set": [], "failed": [], "unbacked": {},
            "source": "calls"}


def _path(value) -> str:
    """A node path as given, whitespace stripped, or "" when not a string."""
    return value.strip() if isinstance(value, str) else ""


def stop_reason(ledger) -> str:
    """The stop_reason the ledger row's ending maps to, "" for a turn that
    ended on the model's own final answer (see the table in the module
    docstring)."""
    if not isinstance(ledger, dict):
        return "error"
    outcome = ledger.get("outcome")
    if outcome == "completed":
        return ""
    if outcome == "no_progress":
        detail = ledger.get("no_progress")
        if isinstance(detail, dict) and detail.get("reason") == "cut":
            return "cut"
        return "no_progress"
    if outcome == "cap_hit":
        cap = ledger.get("cap")
        return _CAP_REASONS.get(cap if isinstance(cap, str) else None, "rounds_cap")
    return _STOP_OUTCOMES.get(outcome, "error") if isinstance(outcome, str) else "error"


def _effective(call):
    """``(name, input)`` of the tool a call ran: a gateway synapse_call_tool
    is read as its inner tool (progress_watch.effective_call)."""
    name, tool_input = call.get("name"), call.get("input")
    try:
        from synapse.panel.progress_watch import effective_call
        name, tool_input = effective_call({"name": name, "input": tool_input})
    except Exception as exc:  # noqa: BLE001 -- read the call as it stands
        logger.debug("turn check: gateway call not unwrapped: %s", exc)
    return name, tool_input if isinstance(tool_input, dict) else {}


def _changed_node(name, tool_input, result) -> str:
    result = result if isinstance(result, dict) else {}
    for key in _CHANGED_KEYS.get(name, ("node",)):
        found = _path(result.get(key)) or _path(tool_input.get(key))
        if found:
            return found
    return ""


def _set_entries(tool_input, result) -> List[Dict]:
    """The "set" entries of one successful houdini_set_parm.

    The name and value are the ones the RESULT reports, so a repaired parm
    name ('lightintensity' -> 'xn__inputsintensity_...') appears as the name
    the handler wrote, not the one the model asked for:

    - single form: ``{"node", "parm", "value"}`` from the result's ``node``,
      ``parm`` (the resolved name) and ``value`` (what was written; a tuple
      write gives one entry whose value is the list). ``observed`` (the
      read-back) is not used.
    - ``parms`` form: one entry per resolved name in the result's ``parms``
      object ({resolved name: value}), in its order.
    - ``flags`` form: no entry (no parm was set; the node is in "changed").

    A result that names no parm falls back to the input's ``parm``/``value``.
    """
    result = result if isinstance(result, dict) else {}
    node = _path(result.get("node")) or _path(tool_input.get("node"))
    if "flags" in result or tool_input.get("flags") is not None:
        return []
    parms = result.get("parms")
    if isinstance(parms, dict) and parms:
        return [{"node": node, "parm": str(k), "value": v} for k, v in parms.items()]
    parm = result.get("parm")
    if isinstance(parm, str) and parm:
        value = result["value"] if "value" in result else tool_input.get("value")
        return [{"node": node, "parm": parm, "value": value}]
    parm = tool_input.get("parm")
    if isinstance(parm, str) and parm:
        return [{"node": node, "parm": parm, "value": tool_input.get("value")}]
    return []


def _why(result) -> str:
    if isinstance(result, dict):
        text = result.get("error") or result.get("message") or result
    else:
        text = result
    return ("" if text is None else str(text))[:WHY_CHARS]


def _changes_scene(name) -> bool:
    """claim_check._changes_scene, minus the gateway tools under their own
    names (claim_check.NO_BACKING_TOOLS): they run nothing in the scene."""
    from synapse.panel.claim_check import NO_BACKING_TOOLS, _changes_scene as changes
    return changes(name) and name not in NO_BACKING_TOOLS


def reply_text(messages) -> str:
    """The text of the request's LAST assistant message (the final answer,
    as the claim check reads it today), without the endings SYNAPSE wrote
    itself (history_view.ending_block). "" when that message has no text,
    or the request (after the artist's last typed message) has no assistant
    message: an earlier round's narration is not the answer."""
    try:
        from synapse.panel.claim_check import _is_typed_message
        from synapse.panel.history_view import ENDING_KEY
        messages = [m for m in messages or () if isinstance(m, dict)]
        start = 0
        for index in range(len(messages) - 1, -1, -1):
            if _is_typed_message(messages[index]):
                start = index + 1
                break
        for message in reversed(messages[start:]):
            if message.get("role") != "assistant":
                continue
            content = message.get("content")
            if isinstance(content, str):
                return content
            if not isinstance(content, list):
                return ""
            parts = [str(b.get("text") or "") for b in content
                     if isinstance(b, dict) and b.get("type") == "text"
                     and ENDING_KEY not in b]
            return " ".join(parts) if any(p.strip() for p in parts) else ""
        return ""
    except Exception as exc:  # noqa: BLE001 -- no text is a valid answer
        logger.debug("turn check: reply text not read: %s", exc)
        return ""


def build_turn_check(messages, request_scope_paths, ledger, reply_text) -> Dict:
    """The turn's self-check record (module docstring). Never raises."""
    reason = ""
    try:
        reason = stop_reason(ledger)
        record = _empty(reason)
        try:
            record["made"] = [_path(p) for p in request_scope_paths or ()
                              if _path(p)]
        except TypeError:
            record["made"] = []

        from synapse.panel.claim_check import request_calls
        last_changing = None
        for call in request_calls(messages):
            name, tool_input = _effective(call)
            if not isinstance(name, str):
                continue
            result = call.get("result")
            if _changes_scene(name):
                last_changing = call
            if call.get("is_error") is True:
                node = ""
                for key in _FAILED_NODE_KEYS:
                    node = _path(tool_input.get(key))
                    if node:
                        break
                record["failed"].append({"tool": name, "node": node, "why": _why(result)})
                continue
            if call.get("is_error") is not False:
                continue        # no result came back: neither failed nor landed
            if name in CHANGED_TOOLS:
                node = _changed_node(name, tool_input, result)
                if node and node not in record["changed"]:
                    record["changed"].append(node)
            if name in SET_TOOLS and len(record["set"]) < SET_CAP:
                record["set"].extend(_set_entries(tool_input, result))
                del record["set"][SET_CAP:]

        try:
            from synapse.panel.claim_check import reply_findings
            record["unbacked"] = reply_findings(reply_text or "", messages) or {}
        except Exception as exc:  # noqa: BLE001 -- the rest of the record stands
            logger.debug("turn check: reply findings skipped: %s", exc)

        if reason:
            record["state"] = "stopped"
        elif last_changing is not None and last_changing.get("is_error") is True:
            record["state"] = "failed"
        elif record["made"] or record["changed"]:
            record["state"] = "changed"
        return record
    except Exception as exc:  # noqa: BLE001 -- a record is always returned
        logger.debug("turn check: record not built: %s", exc)
        fallback = _empty(reason if isinstance(reason, str) else "")
        if fallback["stop_reason"]:
            fallback["state"] = "stopped"
        return fallback
