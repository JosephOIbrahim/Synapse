"""The model's copy of a tool reply. Pure: no hou, no Qt.

Measured on the 5.105.6 seat run (2026-12-09, a 16k-token local model): a
successful create_node reached the model as 2,598 characters, about 100 of
them the result (name, path, type). The rest was internal telemetry the model
never reads: the bridge's ``_integrity`` block, the memory LOOP's observe
receipt (with a local file path in it), its forecast and outcome records, the
undo boilerplate, and a write receipt that repeats the parms and their read
back values.

``shape_tool_results`` is applied to the tool_result blocks the worker is
about to put in the conversation. It returns new blocks and never changes the
ones it is given: the worker's status line, the integrity tracker, the usage
ledger, the journal and the audit trail all read the full result before this
runs, and keep reading it.

What is kept: success, name, path, type, node, parm, observed values, misses,
similar names, hints, warnings, the no-change note (``noop_warning``),
``tuple_values``, ``orphaned_upstream``, and every key this module does not
name. It removes named telemetry; it never keeps a list of allowed keys, so a
field added later reaches the model unless someone decides otherwise.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List, Optional

from synapse.core.tool_results import undo_receipt_line

logger = logging.getLogger(__name__)

#: Keys removed wherever they appear.
DROPPED_KEYS = frozenset({"_integrity", "forecast", "forecast_digest", "forecast_id"})

#: Keys that mark a dict under ``outcome`` as a LOOP forecast/outcome record,
#: not the handler's own outcome sentence.
_FORECAST_MARKERS = frozenset({"forecast_id", "brier", "predicted", "outcome_id",
                               "calibration_eligible"})

#: A failure's outcome object (core.outcomes.OutcomeInfo.to_dict): its message
#: is the error text the model already has.
_OUTCOME_FIELDS = frozenset({"outcome", "code", "message", "next", "dispatched",
                             "retry_after_s", "evidence"})


def _strip_memory_loop(value: Any) -> Any:
    """The part of a ``memory_loop`` block the model can use, or None.

    On a scene edit it is the LOOP's observe receipt (attempt ids, digests, a
    composer file path, a forecast and its outcome): telemetry. On the memory
    context tool (handlers_memory) it also carries the recalled ``memories``,
    which the model asked for; those stay."""
    if isinstance(value, dict):
        memories = value.get("memories")
        if isinstance(memories, list) and memories:
            return {"memories": [strip_for_model(m) for m in memories]}
    return None


def _undo_line(value: Any) -> Any:
    """The undo block as one short sentence."""
    if isinstance(value, dict):
        line = undo_receipt_line({"undo": value})
        if line:
            return line
        for key in ("artist", "label"):
            text = value.get(key)
            if isinstance(text, str) and text:
                return text
        return None
    return value


def _clean_write_receipt(receipt: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A parm-write receipt the model can use, or None when it only repeats
    the reply (applied, read back equal, nothing recovered, no error)."""
    readback = receipt.get("readback") if isinstance(receipt.get("readback"), dict) else {}
    recovery = receipt.get("recovery") if isinstance(receipt.get("recovery"), dict) else {}
    error = receipt.get("error") if isinstance(receipt.get("error"), dict) else {}
    error_text = error.get("message") or error.get("code")
    state = readback.get("state")
    clean = (receipt.get("write") == "applied" and state in ("match", None)
             and recovery.get("state") in ("not_needed", None) and not error_text)
    if clean:
        return None
    out: Dict[str, Any] = {}
    if receipt.get("write") is not None:
        out["write"] = receipt["write"]
    if readback:
        kept = {k: readback[k] for k in ("state", "requested", "observed", "raw_authored")
                if k in readback}
        out["readback"] = kept
    if recovery and recovery.get("state") not in ("not_needed", None):
        out["recovery"] = {k: recovery[k] for k in ("state", "actions") if k in recovery}
    if error_text:
        out["error"] = error_text
    return out


def _clean_authored(authored: Dict[str, Any], node: Any, parm: Any) -> Optional[Dict[str, Any]]:
    """``authored`` without what the reply already says: the written paths when
    they are node/parm, zero keyframe counts, a null frame and the default
    ``refuse`` mode. None when nothing is left."""
    out = dict(authored)
    names = parm if isinstance(parm, list) else [parm]
    if isinstance(node, str) and all(isinstance(n, str) for n in names):
        expected = ["%s/%s" % (node, n) for n in names]
        if out.get("wrote") == expected:
            out.pop("wrote")
    counts = out.get("keyframe_count")
    if isinstance(counts, list) and not any(counts):
        out.pop("keyframe_count")
    elif counts == 0:
        out.pop("keyframe_count")
    if out.get("frame") is None:
        out.pop("frame", None)
    if out.get("mode") == "refuse":
        out.pop("mode")
    return out or None


def _is_failure_outcome(value: Any) -> bool:
    return (isinstance(value, dict) and "code" in value and "dispatched" in value
            and set(value) <= _OUTCOME_FIELDS)


def strip_for_model(payload: Any) -> Any:
    """A copy of ``payload`` without the telemetry the model never reads.

    Recursive, so a batch reply's per-step results are stripped too. Values
    that are not dicts or lists come back as they are."""
    if isinstance(payload, list):
        return [strip_for_model(item) for item in payload]
    if not isinstance(payload, dict):
        return payload
    out: Dict[str, Any] = {}
    for key, value in payload.items():
        if key in DROPPED_KEYS:
            continue
        if key == "memory_loop":
            kept = _strip_memory_loop(value)
            if kept is not None:
                out[key] = kept
            continue
        if key == "outcome" and isinstance(value, dict):
            if _FORECAST_MARKERS & set(value):
                continue
            if _is_failure_outcome(value):
                # The class is useful; message/next/evidence repeat the error.
                out[key] = value.get("outcome")
                continue
        if key == "undo":
            line = _undo_line(value)
            if line is not None:
                out[key] = line
            continue
        if (key == "receipt" and isinstance(value, dict)
                and str(value.get("schema", "")).startswith("synapse.parm-write")):
            kept = _clean_write_receipt(value)
            if kept is not None:
                out[key] = kept
            continue
        out[key] = strip_for_model(value)
    authored = out.get("authored")
    if isinstance(authored, dict):
        kept = _clean_authored(authored, out.get("node"), out.get("parm"))
        if kept is None:
            out.pop("authored")
        else:
            out["authored"] = kept
    # The requested value, when the read-back value is the same.
    if "observed" in out and "value" in out and out["value"] == out["observed"]:
        out.pop("value")
    return out


# ---------------------------------------------------------------------------
# A2: the reply budget on the small-window path
# ---------------------------------------------------------------------------
#
# 16k-token window, about 9k taken by the prompt and the tools: one 10,656-char
# inspect_node (the run's median) was most of what was left. On that path each
# reply is cut to REPLY_BUDGET_CHARS, structurally: the error, names, paths and
# misses first, lists shortened with "...N more", and one last key saying how
# to ask for the rest. The reply stays one JSON object (history readers parse
# it). Large-window providers never get here.

#: Characters one tool reply may take on the small-window path.
REPLY_BUDGET_CHARS = 2000
#: Characters one error reply may take on the small-window path.
ERROR_BUDGET_CHARS = 300
#: Windows up to this many tokens are the small path (panel/history_view.py
#: sends these the append-only view).
SMALL_PATH_MAX_TOKENS = 32_768

#: Keys kept ahead of everything else, and never dropped for room.
_PRIORITY_KEYS = (
    "complete", "synapse_reported_misses", "error", "success", "status", "not_in_the_picture", "outcome", "name",
    "path", "node", "type", "parm", "value", "observed", "value_before", "parms", "tuple_values",
    "noop_warning", "unchanged", "orphaned_upstream", "mismatch", "issues", "found", "shader_nodes", "connections",
    "bypass", "display_node", "display_kept", "display", "display_was", "input", "choice", "also_set",
    "settings_not_read", "left_alone",
)
_PRIORITY_WORDS = ("miss", "error", "warn", "hint", "similar", "suggest", "closest",
                   "note", "orphan", "flag")
#: Other keys worth room before the rest, and keys that go first when room runs out.
_PREFERRED_KEYS = ("parameters", "parms", "children", "nodes", "nodes_created",
                   "connections_made", "network_tree", "results", "overview")
_LOW_KEYS = ("hda", "child_category", "category", "keyframed_parms", "spare_parms",
             "compact", "layout", "badges", "frame_skipped", "framed", "expressions",
             "token_budget", "token_estimate", "node_ceiling", "visit_ceiling")
#: Key the rest-line is written under; json keeps it last.
REST_KEY = "rest"

#: (list items, string chars, other keys per dict), loosest first.
_LEVELS = ((20, 300, 40), (12, 200, 24), (8, 120, 14), (5, 80, 8),
           (3, 60, 5), (2, 40, 3), (1, 40, 1), (1, 40, 0))

#: How to ask for the rest, per tool; real arguments of each tool's schema.
_REST_HINTS = {
    "synapse_inspect_node": ("read the parms you need with houdini_get_parm (node, parm), "
                             "or call synapse_inspect_node again with include_code=false, "
                             "include_geometry=false and include_expressions=false"),
    "synapse_inspect_scene": ("call synapse_inspect_scene again with a deeper root, "
                              "a smaller max_depth or a context_filter, or find=<node name or type>"),
    "synapse_knowledge_lookup": "call synapse_knowledge_lookup again with a narrower query or a smaller k",
    "synapse_solaris_build_graph": "read one node's result with synapse_inspect_node (node)",
}


def _is_priority(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    low = key.lower()
    return key in _PRIORITY_KEYS or any(word in low for word in _PRIORITY_WORDS)


def _cut_string(value: str, limit: int) -> str:
    """``value`` cut to ``limit``. A "Not read" list is cut between items: half
    a path reads as a node that does not exist."""
    head = value[:limit]
    start = head.find("Not read:")
    if start < 0:
        return head + "…"
    at = max(head.rfind(", "), head.rfind("; "), head.rfind(". "))
    if at <= start:
        at = start + len("Not read:")
    return head[:at] + " …"


def _is_level_reply(data: Any) -> bool:
    """inspect_scene's one-level reply, composed to fit (server/level_view.py)."""
    return (isinstance(data, dict) and "search_note" in data
            and isinstance(data.get("at"), dict) and "path" in data["at"])


def _trim(value: Any, items: int, chars: int, keys: int, priority: bool = False) -> Any:
    """``value`` with lists, strings and dicts cut to the level's sizes. A
    priority value keeps more list items; a name is never cut mid-word because
    whole items are dropped, never parts of one."""
    if isinstance(value, str):
        limit = chars * 3 if priority else chars
        return value if len(value) <= limit else _cut_string(value, limit)
    if isinstance(value, list):
        room = max(items, 10) if priority else items
        kept = [_trim(v, items, chars, keys, priority) for v in value[:room]]
        if len(value) > room:
            kept.append("…%d more" % (len(value) - room))
        return kept
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        first = [k for k in value if _is_priority(k)]
        rest = [k for k in value if not _is_priority(k)]
        rest.sort(key=lambda k: (0 if k in _PREFERRED_KEYS else 2 if k in _LOW_KEYS else 1))
        for key in first:
            out[key] = _trim(value[key], items, chars, keys, True)
        for key in rest[:keys]:
            out[key] = _trim(value[key], items, chars, keys, priority)
        if len(rest) > keys:
            left = rest[keys:]
            out["…"] = "%d more keys: %s" % (len(left), ", ".join(str(k) for k in left[:12]))
        return out
    return value


def rest_line(name: Optional[str], kept: int, total: int) -> str:
    how = _REST_HINTS.get(name or "") or (
        "call %s again with a narrower argument (one node, one parm, or a filter)"
        % (name or "the same tool"))
    return "Cut to fit this model's window (%d of %d chars). For the rest, %s." % (kept, total, how)


#: inspect_scene's own accounting. A small window needs the room for the
#: problems and the wiring, and ``search_note`` already says what was read.
_SCENE_ACCOUNTING = frozenset({
    "truncated_reason", "node_ceiling", "record_count", "token_budget",
    "token_estimate", "budget_exceeded", "depth_limited"})


def _slim_scene(data: Any) -> Any:
    """An inspect_scene reply that has a ``search_note``, without the counters
    that say nothing (zero, false, empty). Any other reply comes back as it is."""
    if not (isinstance(data, dict) and "search_note" in data):
        return data
    out = {}
    for key, value in data.items():
        if key in _SCENE_ACCOUNTING or (
                key in ("artist_notes", "network_tree", "truncated", "omitted_count",
                        "issues_omitted_count", "notes_omitted_count") and not value):
            continue
        if key == "overview" and isinstance(value, dict):
            value = {k: value[k] for k in ("node_count", "contexts") if k in value}
        if key == "issues":
            value = [{k: v for k, v in issue.items() if v not in ([], False)}
                     for issue in value]
        out[key] = value
    return out


#: Prims under a material: read them on the shader nodes, not as stage paths.
_SHADING = frozenset({"Shader", "NodeGraph", "GeomSubset"})


def _slim_stage(data: Any, limit: int) -> Any:
    """A stage_info reply for a small window: one line per prim, the shading
    prims counted instead of listed, and no counter that says nothing. A big
    stage keeps its top levels, where an asset's own prim is."""
    if not (isinstance(data, dict) and isinstance(data.get("prims"), list)):
        return data
    listed = [p for p in data["prims"] if isinstance(p, dict) and p.get("type") not in _SHADING]
    out = {k: v for k, v in data.items()
           if v not in (0, False, [], None)
           and k not in ("limit", "prim_count", "inspected_prim_count")
           and not (k.endswith("_total") and k != "prim_total")}
    lines = [("%s %s" % (p.get("path"), p.get("type") or "")).rstrip() for p in listed]
    if len(json.dumps(dict(out, prims=lines), default=str)) > limit:
        lines.sort(key=lambda line: line.count("/"))       # stable: tree order within a level
        room = limit - len(json.dumps(dict(out, prims=[], deeper_prims_not_listed=0), default=str)) - 40
        kept = 0
        for line in lines:
            room -= len(json.dumps(line)) + 2
            if room < 0:
                break
            kept += 1
        out["deeper_prims_not_listed"] = len(lines) - kept
        lines = lines[:kept]
    out["prims"] = lines
    if len(listed) < len(data["prims"]):
        out["shading_prims_not_listed"] = len(data["prims"]) - len(listed)
    return out


def budget_value(data: Any, name: Optional[str] = None,
                 limit: int = REPLY_BUDGET_CHARS) -> Any:
    """``data`` (a decoded reply) within ``limit`` characters as JSON, or
    ``data`` itself when it fits."""
    if name == "synapse_inspect_scene":
        if _is_level_reply(data):
            return data
        data = _slim_scene(data)
    elif name == "houdini_stage_info":
        data = _slim_stage(data, limit)
    total = len(json.dumps(data, default=str))
    if total <= limit:
        return data
    note_room = len(rest_line(name, total, total)) + 16
    for items, chars, keys in _LEVELS:
        trimmed = _trim(data, items, chars, keys)
        if len(json.dumps(trimmed, default=str)) + note_room <= limit:
            break
    else:
        # Still too big: the leading part of the text, as one string.
        text = json.dumps(_trim(data, 1, 40, 0), default=str)
        trimmed = {"partial": text[:max(limit - note_room - 20, 0)] + "…"}
    if isinstance(trimmed, dict):
        out = dict(trimmed)
    else:
        out = {"items": trimmed}
    out.pop(REST_KEY, None)
    out[REST_KEY] = rest_line(name, len(json.dumps(out, default=str)), total)
    if len(json.dumps(out, default=str)) <= limit:
        return out
    # Priority keys alone were over the limit: the leading part as one string.
    # JSON escaping can lengthen a string, so it is shortened until it fits.
    piece = json.dumps(_trim(data, 1, 40, 0), default=str)
    while True:
        out = {"partial": piece + "…",
               REST_KEY: rest_line(name, len(piece), total)}
        if len(json.dumps(out, default=str)) <= limit or not piece:
            return out
        over = len(json.dumps(out, default=str)) - limit
        piece = piece[:max(len(piece) - max(over, len(piece) // 10, 1), 0)]


def budget_text(text: str, name: Optional[str] = None,
                limit: int = REPLY_BUDGET_CHARS) -> str:
    """Plain (not JSON) reply text within ``limit``, cut at a line or word."""
    if not isinstance(text, str) or len(text) <= limit:
        return text
    line = rest_line(name, limit, len(text))
    room = max(limit - len(line) - 2, 0)
    cut = text[:room]
    for sep in ("\n", " "):
        at = cut.rfind(sep)
        if at > room // 2:
            cut = cut[:at]
            break
    return cut + "…\n" + line


def small_path(worker: Any) -> bool:
    """True when the worker's model is on the small-window path: a window up
    to ``SMALL_PATH_MAX_TOKENS`` it reported, or the small window a provider
    asked to assume (``_compact_inspect``). Never raises."""
    try:
        if getattr(worker, "_compact_inspect", False) is True:
            return True
        if getattr(worker, "_stable_history", False) is True:
            return True
        window = getattr(worker, "_window", None)
        return (isinstance(window, int) and not isinstance(window, bool)
                and 0 < window <= SMALL_PATH_MAX_TOKENS)
    except Exception:  # noqa: BLE001
        logger.debug("model_reply: window size unreadable", exc_info=True)
        return False


# ---------------------------------------------------------------------------
# The blocks the worker puts in the conversation
# ---------------------------------------------------------------------------

def _load(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _shape_text(text: str, is_error: bool, name: Optional[str], small_window: bool) -> str:
    """One text body of a tool result, as the model should read it."""
    data = _load(text)
    if is_error:
        from synapse.core.outcomes import model_error_text
        reading = isinstance(name, str) and name.startswith(("houdini_get_", "synapse_inspect"))
        limit = ERROR_BUDGET_CHARS if small_window else None
        if isinstance(data, dict) and isinstance(data.get("error"), str):
            data = dict(data, error=model_error_text(data["error"], limit, reading))
        elif not isinstance(data, (dict, list)):
            return model_error_text(text, limit, reading)
    if isinstance(data, (dict, list)):
        data = strip_for_model(data)
        if small_window:
            data = budget_value(data, name)
        return json.dumps(data, default=str)
    if small_window:
        return budget_text(text, name)
    return text


def shape_tool_result(block: Dict[str, Any], name: Optional[str] = None,
                      small_window: bool = False) -> Dict[str, Any]:
    """A copy of one tool_result block with its content shaped for the model."""
    if not (isinstance(block, dict) and block.get("type") == "tool_result"):
        return block
    content = block.get("content")
    is_error = bool(block.get("is_error"))
    if isinstance(content, str):
        shaped = _shape_text(content, is_error, name, small_window)
        return block if shaped == content else dict(block, content=shaped)
    if isinstance(content, list):
        parts: List[Any] = []
        changed = False
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                shaped = _shape_text(part["text"], is_error, name, small_window)
                if shaped != part["text"]:
                    part, changed = dict(part, text=shaped), True
            parts.append(part)
        return dict(block, content=parts) if changed else block
    return block


def shape_tool_results(blocks: Iterable[Any], small_window: bool = False,
                       calls: Optional[Iterable[Any]] = None) -> List[Any]:
    """New tool_result blocks for the model; ``blocks`` is not changed.

    ``calls`` are the round's tool_use blocks, read for each result's tool
    name. ``small_window`` is the worker's small-window flag."""
    names: Dict[str, str] = {}
    for call in calls or ():
        if isinstance(call, dict) and isinstance(call.get("id"), str):
            name = call.get("name")
            # A gateway call is shaped as the tool it ran (tool_gateway.py).
            inner = call.get("input") if name == "synapse_call_tool" else None
            if isinstance(inner, dict) and isinstance(inner.get("name"), str) and inner["name"].strip():
                name = inner["name"].strip()
            names[call["id"]] = name
    out = []
    for block in blocks or ():
        name = names.get(block.get("tool_use_id")) if isinstance(block, dict) else None
        try:
            out.append(shape_tool_result(block, name, small_window))
        except Exception:  # noqa: BLE001 -- a shaping fault never costs the result
            logger.debug("model_reply: shaping skipped for %s", name, exc_info=True)
            out.append(block)
    return out
