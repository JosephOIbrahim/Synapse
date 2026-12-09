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
from typing import Any, Dict, Iterable, List, Optional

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
    if isinstance(data, (dict, list)):
        return json.dumps(strip_for_model(data), default=str)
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
            names[call["id"]] = call.get("name")
    out = []
    for block in blocks or ():
        name = names.get(block.get("tool_use_id")) if isinstance(block, dict) else None
        try:
            out.append(shape_tool_result(block, name, small_window))
        except Exception:  # noqa: BLE001 -- a shaping fault never costs the result
            out.append(block)
    return out
