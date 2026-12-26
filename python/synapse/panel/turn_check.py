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
     "set": [{"node", "parm", "value", "asked", "landed"}],
                                         # first SET_CAP, in call order
     "landed_differently": [{"node", "parm", "asked", "landed"}],
                                         # or one call-level entry, see below
     "failed": [{"tool", "node", "why"}],  # unconfirmed marks lost edit replies
     "held": [{"tool", "node"}],           # waits for the artist's yes; not a failure. Absent when none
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
3. ``changed`` when ``made`` or ``changed`` is non-empty. A houdini_set_parm
   call puts its node in ``changed`` only when at least one of its entries
   landed as asked (or was not read back); a call whose every entry landed
   differently is in ``landed_differently`` instead.
4. ``unchanged``.

A ``parms`` call the handler says missed, whose result cannot say which parm
(a receipt without per-element verdicts, two or more token/index pairs left
open), adds ONE call-level entry to ``landed_differently``:
``{"node", "parm": "a or b", "asked": [..], "landed": [..], "one_of": True}``,
so the turn still warns without blaming a parm that may have landed.

``build_turn_check`` never raises: on input it cannot read it returns the
record with empty lists.
"""

from __future__ import annotations

import logging
import re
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
            "made": [], "changed": [], "set": [], "landed_differently": [],
            "failed": [], "unbacked": {}, "source": "calls"}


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
      write gives one entry whose value is the list).
    - ``parms`` form: one entry per resolved name in the result's ``parms``
      object ({resolved name: value}), in its order.
    - ``flags`` form: no entry (no parm was set; the node is in "changed").

    A result that names no parm falls back to the input's ``parm``/``value``.

    Each entry also carries ``asked`` (= ``value``) and ``landed``: what the
    parm read back after the write, from the call's own result
    (parm_authored.author_parm_write's ``observed``, the eval() after the
    write; for the ``parms`` form split per parm along ``authored.wrote``).
    ``landed`` is None when the result has no read-back. ``as_asked`` is the
    handler's own verdict where the result has it (``mismatch``, decided by
    parm_authored._readback), else _readback's comparison applied here
    (see _landed_as_asked). In the ``parms`` form the receipt read-back's
    per-element ``match`` list (_element_verdicts) decides each row when the
    result has it; a receipt without it keeps the guess below.
    2026-12-12, run 26481e: resolutionMenu asked
    "1600 900 1" and read back "8192 8192 1"; the row said it was set.
    """
    result = result if isinstance(result, dict) else {}
    node = _path(result.get("node")) or _path(tool_input.get("node"))
    if "flags" in result or tool_input.get("flags") is not None:
        return []
    observed = result.get("observed")
    verdict = result.get("mismatch") if isinstance(result.get("mismatch"), bool) else None
    raw = _raw_authored(result)
    parms = result.get("parms")
    if isinstance(parms, dict) and parms:
        landed = _split_observed(parms, result)
        per_parm = _element_verdicts(parms, result)
        out = []
        for k, v in parms.items():
            got = landed.get(k) if landed is not None else None
            if verdict is False:
                same = True
            elif per_parm is not None and per_parm.get(k) is not None:
                same = per_parm[k]  # the handler's own per-element answer
            elif got is None:
                same = None if verdict is None else False
            elif _menu_pair(v, got):
                same = None     # token vs index: only the parm's menu can say
            else:
                same = _landed_as_asked(v, got)
            out.append(_entry(node, str(k), v, got, same))
        # The handler said something missed and no other parm accounts for it:
        # a lone token/index pair is then the miss (it was compared against the
        # menu in the handler). Two or more such pairs stay without a verdict.
        open_pairs = [e for e in out if "as_asked" not in e and e.get("landed") is not None]
        if verdict is True and len(open_pairs) == 1 and not any(
                e.get("as_asked") is False for e in out):
            open_pairs[0]["as_asked"] = False
        return out
    parm = result.get("parm")
    if isinstance(parm, str) and parm:
        value = result["value"] if "value" in result else tool_input.get("value")
        if verdict is not None:
            same = not verdict
        elif "observed" in result and _menu_pair(value, observed):
            same = None         # token vs index: only the parm's menu can say
        elif "observed" in result:
            same = _landed_as_asked(value, observed, raw)
        else:
            same = None
        return [_entry(node, parm, value, observed if "observed" in result else None, same)]
    parm = tool_input.get("parm")
    if isinstance(parm, str) and parm:
        return [_entry(node, parm, tool_input.get("value"), None, None)]
    return []


def _call_level_miss(entries, result):
    """One ``landed_differently`` entry for a missed ``parms`` call no row
    accounts for, or None.

    The handler said the call missed (``mismatch`` True), no row says which
    parm, and two or more rows are token/index pairs only the menu can judge
    (a receipt written before the read-back named its elements). A lone pair
    is already the miss (_set_entries). Review S3 addendum, 2026-12-13."""
    if not (isinstance(result, dict) and result.get("mismatch") is True
            and len(entries) > 1):
        return None
    open_pairs = [e for e in entries
                  if "as_asked" not in e and e.get("landed") is not None]
    if len(open_pairs) < 2:
        return None
    return {"node": open_pairs[0]["node"],
            "parm": " or ".join(str(e["parm"]) for e in open_pairs),
            "asked": [e["asked"] for e in open_pairs],
            "landed": [e["landed"] for e in open_pairs],
            "one_of": True}


def _entry(node, parm, asked, landed, same):
    entry = {"node": node, "parm": parm, "value": asked, "asked": asked, "landed": landed}
    if same is not None:
        entry["as_asked"] = bool(same)
    return entry


def _raw_authored(result):
    """The authored text the handler read back, when the result kept it."""
    receipt = result.get("receipt")
    readback = receipt.get("readback") if isinstance(receipt, dict) else None
    raw = readback.get("raw_authored") if isinstance(readback, dict) else None
    return raw if isinstance(raw, str) else None


def _split_observed(parms, result):
    """``{parm: what it read back}`` for a ``parms`` write, or None.

    ``observed`` is one flat list over every component written, in the order
    of ``authored.wrote`` (component names): a parm's components are the run
    of names equal to it, or starting with it (``res_override`` ->
    ``res_overridex``, ``res_overridey``). One component reads back as a
    value, several as a list."""
    return _split_along_wrote(parms, result.get("observed"), result)


def _element_verdicts(parms, result):
    """``{parm: True | False | None}`` from the receipt read-back's per-element
    ``match`` list (parm_authored._readback ``elements``), or None when the
    result has no such list (a receipt written before it existed).

    A parm with several components missed when any component did, landed
    when all did, and has no verdict otherwise."""
    receipt = result.get("receipt")
    readback = receipt.get("readback") if isinstance(receipt, dict) else None
    elements = readback.get("elements") if isinstance(readback, dict) else None
    if not isinstance(elements, list) or not elements:
        return None
    flags = [e.get("match") if isinstance(e, dict) else None for e in elements]
    flags = [f if isinstance(f, bool) else None for f in flags]
    split = _split_along_wrote(parms, flags, result)
    if split is None:
        return None
    out = {}
    for key, got in split.items():
        got = got if isinstance(got, list) else [got]
        out[key] = (False if any(f is False for f in got)
                    else True if all(f is True for f in got) else None)
    return out


def _split_along_wrote(parms, flat, result):
    """A flat per-component list split into ``{parm: value or list}`` along
    ``authored.wrote`` (see _split_observed), or None when it does not fit."""
    observed = flat
    authored = result.get("authored")
    wrote = authored.get("wrote") if isinstance(authored, dict) else None
    if not (isinstance(observed, list) and isinstance(wrote, list)
            and len(observed) == len(wrote)):
        return None
    names = [str(w).rsplit("/", 1)[-1] for w in wrote]
    keys = [str(k) for k in parms]
    out, i = {}, 0
    for key in keys:
        if i < len(names) and names[i] == key:
            n = 1
        else:
            n = 0
            while (i + n < len(names) and names[i + n].startswith(key)
                   and names[i + n] not in keys):
                n += 1
        if n == 0:
            return None
        out[key] = observed[i] if n == 1 else observed[i:i + n]
        i += n
    return out if i == len(names) else None


def _menu_pair(asked, landed) -> bool:
    """True when one side is a menu token and the other an index: a string
    asked and an int read back, or the other way round (never a bool).

    A menu parm written by token reads back its index (houdini 22.0.400:
    light::2.0 lighttype, scatter::2.0 generateby), and only the parm's own
    menu can say whether "point" is index 2. The handler settles that per
    call (parm_authored._menu_match); a ``parms`` result carries one verdict
    for the whole call, so when it says something did not land, the row
    cannot pick out which parm without the menu. Such a pair gets no
    verdict here: the row does not say it landed differently."""
    kinds = {type(asked), type(landed)}
    return kinds == {str, int}


def _landed_as_asked(asked, landed, raw=None) -> bool:
    """parm_authored._readback's rule, on values a result carries: a string
    request against the authored text when the result kept it, else each
    component under parm_authored._close (1e-9). One value asked for a tuple
    is compared against every component, as the handler writes it."""
    from synapse.server.parm_authored import _close
    if isinstance(asked, str) and raw is not None:
        return raw == asked
    want = list(asked) if isinstance(asked, (list, tuple)) else [asked]
    got = list(landed) if isinstance(landed, (list, tuple)) else [landed]
    if len(want) == 1 and len(got) > 1:
        want = want * len(got)
    return len(want) == len(got) and all(_close(a, b) for a, b in zip(want, got))


#: What the panel's rules put around a reason, for the model (worker_policy.denial_tool_result).
_NOT_PERMITTED = re.compile(
    r"^Tool '[^']*' is not permitted for the panel worker: (.*?\.)(?: Tell the artist that; no other tool "
    r"does it\.| Choose a different, lower-privilege approach\.)$", re.S)


def _why(result) -> str:
    if isinstance(result, dict):
        text = result.get("error") or result.get("message") or result
    else:
        text = result
    # The transport's wrapping is not part of the reason, and would use up the room.
    text = "" if text is None else str(text)
    for wrap in ("Hit a snag processing that request: ", " Next: Read the error; it names what failed."):
        text = text.replace(wrap, "")
    refused = _NOT_PERMITTED.match(text)
    if refused:
        text = refused.group(1)
        if len(text) > WHY_CHARS and ". " in text[:WHY_CHARS + 1]:      # whole sentences only
            text = text[:text.rfind(". ", 0, WHY_CHARS + 1) + 1]
    return text.removeprefix("failed: ")[:WHY_CHARS]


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

        from synapse.panel.claim_check import held, request_calls, retry_blocked, wrong_node
        last_changing = None
        pending = None
        for call in request_calls(messages):
            if retry_blocked(call):
                record["retry_blocked"] = True
                continue
            name, tool_input = _effective(call)
            if not isinstance(name, str):
                continue
            result = call.get("result")
            if (isinstance(result, dict) and result.get("dispatched") == "no"
                    and result.get("outcome") == "unknown_outcome"):
                continue        # the refused second send: the first one has its row
            if wrong_node(call):
                continue        # never sent; the edit that followed has its own row
            if held(call):
                record.setdefault("held", []).append(
                    {"tool": name, "node": _path(tool_input.get("node")) or _path(tool_input.get("target"))})
                continue
            if record.get("held") and call.get("is_error") is True:
                continue        # "not run" after a held call: nothing failed there either
            if _changes_scene(name):
                last_changing = call
                if pending is not None:
                    pending[0].pop("later_read", None)
                    pending = None
            elif pending is not None and name == "houdini_get_parm":
                # A later scalar observation can describe the value, never who
                # changed it. Require both the request and reply to identify it.
                entry, parm = pending
                if tool_input.get("node") == entry["node"] and tool_input.get("parm") == parm:
                    entry.pop("later_read", None)
                    if (call.get("is_error") is False and isinstance(result, dict)
                            and result.get("node") == entry["node"] and result.get("parm") == parm
                            and result.get("is_tuple") is False
                            and type(result.get("value")) in (int, float)
                            and float("-inf") < result["value"] < float("inf")):
                        entry["later_read"] = {"parm": parm, "value": result["value"]}
            if call.get("is_error") is True:
                node = ""
                for key in _FAILED_NODE_KEYS:
                    node = _path(tool_input.get(key))
                    if node:
                        break
                entry = {"tool": name, "node": node, "why": _why(result)}
                if (isinstance(result, dict) and result.get("outcome") == "unknown_outcome"
                        and _changes_scene(name)):
                    entry["unconfirmed"] = True
                    parm = tool_input.get("parm")
                    if (name == "houdini_set_parm" and node.startswith("/")
                            and isinstance(parm, str) and parm and isinstance(tool_input.get("node"), str)
                            and tool_input["node"] == node):
                        pending = entry, parm
                record["failed"].append(entry)
                continue
            if call.get("is_error") is not False:
                continue        # no result came back: neither failed nor landed
            entries = _set_entries(tool_input, result) if name in SET_TOOLS else []
            off = [e for e in entries if e.get("as_asked") is False]
            one_of = _call_level_miss(entries, result) if not off else None
            if one_of is not None and len(record["landed_differently"]) < SET_CAP:
                record["landed_differently"].append(one_of)
            for e in off:
                if len(record["landed_differently"]) < SET_CAP:
                    record["landed_differently"].append(
                        {"node": e["node"], "parm": e["parm"],
                         "asked": e["asked"], "landed": e["landed"]})
            if name in CHANGED_TOOLS and not (entries and len(off) == len(entries)):
                node = _changed_node(name, tool_input, result)
                if node and node not in record["changed"]:
                    record["changed"].append(node)
            if entries and len(record["set"]) < SET_CAP:
                record["set"].extend(entries)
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
