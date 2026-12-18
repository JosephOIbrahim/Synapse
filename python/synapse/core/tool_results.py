"""Shared decoding of raw host results and MCP CallToolResult envelopes."""
import json


def _validate_content_block(block):
    """Check required fields without discarding annotations or extension data."""
    valid = False
    if isinstance(block, dict):
        kind = block.get("type")
        if kind == "text":
            valid = isinstance(block.get("text"), str)
        elif kind in ("image", "audio"):
            valid = (isinstance(block.get("data"), str)
                     and isinstance(block.get("mimeType"), str))
        elif kind == "resource_link":
            valid = (isinstance(block.get("uri"), str)
                     and isinstance(block.get("name"), str))
        elif kind == "resource":
            resource = block.get("resource")
            valid = (isinstance(resource, dict)
                     and isinstance(resource.get("uri"), str)
                     and any(key in resource for key in ("text", "blob"))
                     and all(isinstance(resource[key], str)
                             for key in ("text", "blob") if key in resource))
    if not valid:
        raise RuntimeError("MCP returned unreadable tool content; outcome is unconfirmed.")


def unpack_tool_result(value):
    """Return (payload, is_error), retaining receipt fields in the payload.

    A direct handler dictionary is already a payload. Our MCP serializer puts
    that dictionary in one JSON text block; external structured content has the
    same role. Other content blocks remain intact rather than being discarded.
    A malformed envelope is an error, never evidence that dispatch did not run.

    A failed envelope that carries only a receipt (in ``structuredContent`` or
    in ``_meta["synapse/outcome"]``) returns that receipt as its payload: the
    transport lost the detail, not the failure or its evidence.
    """
    if not isinstance(value, dict):
        return value, False
    content = value.get("content")
    # Successful MCP serializers may omit isError. A malformed block list
    # must still be validated instead of mistaken for an ordinary payload.
    is_envelope = ("isError" in value or "structuredContent" in value
                   or isinstance(content, list))
    if not is_envelope:
        return value, False
    is_error = value.get("isError", False)
    if type(is_error) is not bool:
        raise RuntimeError("MCP returned an unreadable tool error flag; outcome is unconfirmed.")
    if "content" in value:
        if not isinstance(content, list):
            raise RuntimeError("MCP returned unreadable tool content; outcome is unconfirmed.")
        for block in content:
            _validate_content_block(block)
    if "structuredContent" in value:
        payload = value["structuredContent"]
        if not isinstance(payload, dict):
            raise RuntimeError("MCP returned unreadable structured tool content; outcome is unconfirmed.")
        return payload, is_error
    if not isinstance(content, list):
        raise RuntimeError("MCP returned unreadable tool content; outcome is unconfirmed.")
    if len(content) == 1 and isinstance(content[0], dict) and content[0].get("type") == "text":
        text = content[0].get("text")
        if not isinstance(text, str):
            raise RuntimeError("MCP returned unreadable tool text; outcome is unconfirmed.")
        try:
            return json.loads(text), is_error
        except (ValueError, TypeError):
            receipt = failure_receipt(value)
            if is_error and receipt is not None:
                return {"receipt": receipt}, True
            return text, is_error
    return value, is_error


def failure_receipt(value):
    """The structured write receipt a failed result or exception carries.

    Every advertised route can lose the text detail and still keep this record:
    the ``/mcp`` producer puts the handler payload in ``structuredContent``; a
    failure serialized by ``core.outcomes.tool_result`` keeps it under
    ``_meta["synapse/outcome"]["evidence"]["receipt"]``; a direct handler
    payload or a raised exception (``.receipt``) carries it at the top. Returns
    None when there is no receipt — never an empty stand-in.
    """
    if isinstance(value, BaseException):
        direct = getattr(value, "receipt", None)
        if isinstance(direct, dict):
            return direct
        outcome = getattr(value, "outcome", None)
        if isinstance(outcome, dict):
            return _receipt_from_outcome(outcome)
        return None
    if not isinstance(value, dict):
        return None
    structured = value.get("structuredContent")
    if isinstance(structured, dict) and isinstance(structured.get("receipt"), dict):
        return structured["receipt"]
    meta = value.get("_meta")
    if isinstance(meta, dict):
        found = _receipt_from_outcome(meta.get("synapse/outcome"))
        if found is not None:
            return found
    direct = value.get("receipt")
    return direct if isinstance(direct, dict) else None


def failure_detail(value, message=None):
    """The text a refused tool result carries, with its receipt beside it.

    A consumer that only owns a message channel — a Qt ``failed(str)`` signal,
    a tool_result ``content`` string — still owes the caller the machine
    readable receipt, or the write's evidence dies at the last hop. Returns
    *message* unchanged for ordinary errors without a receipt. A lost reply
    carries its uncertainty separately, never a fabricated receipt.
    """
    text = str(value) if message is None else message
    receipt = failure_receipt(value)
    outcome = getattr(value, "outcome", None)
    if (getattr(value, "outcome_code", None) == "transport.reply_lost"
            or (isinstance(value, dict) and value.get("outcome") == "unknown_outcome")
            or (isinstance(outcome, dict) and outcome.get("outcome") == "unknown_outcome")):
        detail = {"error": text, "outcome": "unknown_outcome"}
        if receipt is not None:
            detail["receipt"] = receipt
        return json.dumps(detail, default=str)
    if receipt is None:
        return text
    return json.dumps({"error": text, "receipt": receipt}, default=str)


def _receipt_from_outcome(outcome):
    if not isinstance(outcome, dict):
        return None
    evidence = outcome.get("evidence")
    if isinstance(evidence, dict) and isinstance(evidence.get("receipt"), dict):
        return evidence["receipt"]
    return None


def unpack_with_receipt(value):
    """``(payload, is_error, receipt)`` for a caller that needs all three."""
    payload, is_error = unpack_tool_result(value)
    receipt = failure_receipt(value)
    if receipt is None and isinstance(payload, dict):
        receipt = failure_receipt(payload)
    return payload, is_error, receipt


def carry_structured(target, source):
    """Give a rewrapped result the failed source's ``structuredContent``.

    ``core.outcomes.tool_result`` builds a fresh MCP result and copies only the
    non-text content blocks, so a handler payload that rode in
    ``structuredContent`` (the parm-write receipt is one) is dropped by every
    rewrap even though the failure itself survives. The /mcp transport,
    its marshalled path and the read-only fast path all rewrap with that
    builder; each hands the source here. Returns *target* so a call site can
    wrap the builder inline.
    """
    if isinstance(target, dict) and isinstance(source, dict):
        structured = source.get("structuredContent")
        if isinstance(structured, dict):
            target["structuredContent"] = structured
    return target


#: The opening words of every artist-facing undo receipt. Minted by
#: ``synapse.server.handler_helpers.undo_receipt``; read back by the panel
#: (``synapse.panel.activity``). One spelling, shared, so the two never drift.
UNDO_RECEIPT_PREFIX = "Check the next step before Ctrl+Z. This group was for "
_LEGACY_UNDO_PREFIX = "One Ctrl+Z reverses: "


def undo_receipt_line(result):
    """The artist-facing undo sentence a handler result carries, or ``""``.

    Only a receipt minted by ``undo_receipt`` (prefix intact) counts: a
    hand-built or truncated ``undo`` block renders nothing rather than a
    promise nobody computed.
    """
    if not isinstance(result, dict):
        return ""
    undo = result.get("undo")
    if not isinstance(undo, dict):
        return ""
    artist = undo.get("artist")
    if isinstance(artist, str) and artist.startswith(UNDO_RECEIPT_PREFIX):
        return artist
    if isinstance(artist, str) and artist.startswith(_LEGACY_UNDO_PREFIX):
        return UNDO_RECEIPT_PREFIX + artist[len(_LEGACY_UNDO_PREFIX):]
    return ""


# 9/30: one 24 MB tool result made every later request exceed the model service's payload limit (HTTP 413)
# until the history was reset by hand. Each result is bounded before it enters history.
_MAX_TOOL_RESULT_CHARS = 96_000


def cap_tool_results(blocks, limit=_MAX_TOOL_RESULT_CHARS):
    """Copy of ``blocks`` with every string tool_result content cut to ``limit`` characters plus a note."""
    capped = []
    for block in blocks:
        content = block.get("content") if isinstance(block, dict) else None
        if (isinstance(block, dict) and block.get("type") == "tool_result"
                and isinstance(content, str) and len(content) > limit):
            note = ("\n[SYNAPSE kept the first %d of %d characters of this tool result. Ask for a narrower "
                    "query, a count, bounds, or specific items instead of the full data.]" % (limit, len(content)))
            block = dict(block, content=content[:limit] + note)
        capped.append(block)
    return capped


def cap_history(messages, limit=_MAX_TOOL_RESULT_CHARS):
    """Apply cap_tool_results to every user message in a stored conversation (a restored history may predate the cap)."""
    out = []
    for message in messages or []:
        if isinstance(message, dict) and message.get("role") == "user" and isinstance(message.get("content"), list):
            message = dict(message, content=cap_tool_results(message["content"], limit))
        out.append(message)
    return out


# 12/06: a model with a 16,384-token window built a light, then inspected it. The 31,827-character
# result (10,212 tokens by the model server's count) made the next request 20,023 tokens. The server
# refused it and every later request in that conversation, because the result stayed in the history.
# So each request is fitted to the window just before it is sent; the stored history is left whole.
#
# The fit works on an ESTIMATE. Characters per token run from about 1 (lists of floats) to 4 (prose);
# 3.1 was measured on that result and 3.0 is used here. When the estimate is wrong the server says so
# with its own count, and the worker fits again under a ``cap_chars`` worked out from that count
# (panel/claude_worker.py). The estimate decides how much is cut the first time, never whether the
# request finally fits.
_FIT_CHARS_PER_TOKEN = 3.0
#: The system prompt and tool schemas are denser prose: 3.6 measured (claude_worker._window_too_small).
_FIT_OVERHEAD_CHARS_PER_TOKEN = 3.6
#: Tokens kept free for the model's reply.
_FIT_REPLY_TOKENS = 1024
#: An earlier tool result is shortened to this many characters when the history is still too long.
_FIT_STUB_CHARS = 600
#: No single tool result is cut below this many characters by the per-result limit.
_FIT_MIN_RESULT_CHARS = 2000
#: What a chat template adds around each message, tool call and tool result, in characters
#: (role markers, ids, call wrappers). 150 small calls rendered at about 60 tokens a call more
#: than their text.
_FIT_MESSAGE_FRAME_CHARS = 12
_FIT_BLOCK_FRAME_CHARS = 90


def _fit_note(kept, total):
    return ("\n[SYNAPSE kept the first %d of %d characters of this tool result so the conversation fits "
            "this model's context window. Call the tool again with a narrower request if you need the rest.]"
            % (kept, total))


def _result_chars(content):
    """Characters a tool result's ``content`` is sent as (a list is joined the way the providers join it)."""
    if isinstance(content, str):
        return len(content)
    if not isinstance(content, list):
        return 0 if content is None else len(str(content))
    total = 0
    for block in content:
        if isinstance(block, dict):
            kind = block.get("type")
            if kind == "text":
                total += len(block.get("text") or "")
            elif kind != "image":           # an image's cost is not text; the server's count covers it
                total += len(json.dumps(block, default=str))
        else:
            total += len(str(block))
    return total


def _message_chars(message):
    """Estimated characters one message costs: its text plus what the chat template wraps around it."""
    if not isinstance(message, dict):
        return 0
    content = message.get("content")
    total = _FIT_MESSAGE_FRAME_CHARS
    if isinstance(content, str):
        return total + len(content)
    if not isinstance(content, list):
        return total
    for block in content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            total += len(block.get("text") or "")
        elif kind == "tool_use":
            total += (_FIT_BLOCK_FRAME_CHARS + len(block.get("name") or "")
                      + len(json.dumps(block.get("input"), default=str)))
        elif kind == "tool_result":
            total += _FIT_BLOCK_FRAME_CHARS + _result_chars(block.get("content"))
    return total


def history_chars(messages):
    """Estimated characters a conversation costs the model's window (images not counted)."""
    return sum(_message_chars(m) for m in messages or [] if isinstance(m, dict))


def window_char_budget(window, overhead_chars=0, cap_chars=None):
    """Characters of history a model with ``window`` tokens can be sent, or None when nothing bounds it.

    ``overhead_chars`` is the system prompt plus the tool schemas, which are sent with every request.
    ``cap_chars`` is a ceiling learned from a refusal by the model service; it applies even when the
    window is unknown."""
    cap = cap_chars if isinstance(cap_chars, int) and not isinstance(cap_chars, bool) and cap_chars >= 0 else None
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return cap
    overhead_tokens = max(int(overhead_chars or 0), 0) / _FIT_OVERHEAD_CHARS_PER_TOKEN
    room = max(int((window - _FIT_REPLY_TOKENS - overhead_tokens) * _FIT_CHARS_PER_TOKEN), 0)
    return room if cap is None else min(room, cap)


def cap_after_refusal(sent_chars, overhead_chars, request_tokens, window_tokens):
    """The ``cap_chars`` for the next try after the model service refused a request for size.

    ``sent_chars`` is ``history_chars`` of what was sent. With the service's two counts, the history
    is cut by the share of its tokens that has to go for the request to come in a tenth under the
    window; the system prompt and tools cannot be cut, so they are taken out of the request first
    (estimated, and never taken as more than nine tenths of it). Without the counts it is halved."""
    sent = max(int(sent_chars or 0), 0)
    if not (request_tokens and window_tokens):
        return sent // 2
    overhead_tokens = max(int(overhead_chars or 0), 0) / _FIT_OVERHEAD_CHARS_PER_TOKEN
    history_tokens = max(request_tokens - overhead_tokens, request_tokens * 0.1)
    keep = 1.0 - (request_tokens - 0.9 * window_tokens) / history_tokens
    return max(int(sent * min(max(keep, 0.0), 0.9)), 0)


def _cut_text(text, limit):
    """``text`` cut to ``limit`` characters plus the note, or None when that would not make it shorter."""
    if not isinstance(text, str):
        return None
    note = _fit_note(limit, len(text))
    if len(text) <= limit + len(note):
        return None
    return text[:limit] + note


def _shorten_block(block, limit):
    """A tool_result block with its text cut to ``limit`` characters, or the same block when nothing was cut."""
    if not (isinstance(block, dict) and block.get("type") == "tool_result"):
        return block
    content = block.get("content")
    if isinstance(content, str):
        cut = _cut_text(content, limit)
        return block if cut is None else dict(block, content=cut)
    if isinstance(content, list):
        parts, changed = [], False
        for part in content:
            cut = (_cut_text(part.get("text"), limit)
                   if isinstance(part, dict) and part.get("type") == "text" else None)
            if cut is not None:
                part, changed = dict(part, text=cut), True
            parts.append(part)
        return dict(block, content=parts) if changed else block
    return block


def _shorten_results(message, limit):
    """``message`` with every tool result longer than ``limit`` cut to ``limit`` characters and a note."""
    content = message.get("content") if isinstance(message, dict) else None
    if not (isinstance(message, dict) and message.get("role") == "user" and isinstance(content, list)):
        return message
    blocks = [_shorten_block(block, limit) for block in content]
    if all(new is old for new, old in zip(blocks, content)):
        return message
    return dict(message, content=blocks)


def _is_typed(message):
    return isinstance(message, dict) and message.get("role") == "user" and isinstance(message.get("content"), str)


def _is_call(message):
    content = message.get("content") if isinstance(message, dict) else None
    return (isinstance(message, dict) and message.get("role") == "assistant" and isinstance(content, list)
            and any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content))


def _is_answer(message):
    content = message.get("content") if isinstance(message, dict) else None
    return (isinstance(message, dict) and message.get("role") == "user" and isinstance(content, list)
            and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content))


def _stub_oldest_first(fitted, budget):
    """Shorten tool results to the stub one at a time, oldest first, until ``fitted`` is within ``budget``."""
    total = history_chars(fitted)
    for index, message in enumerate(fitted):
        if total <= budget:
            break
        content = message.get("content") if isinstance(message, dict) else None
        if not (isinstance(message, dict) and message.get("role") == "user" and isinstance(content, list)):
            continue
        for position in range(len(content)):
            if total <= budget:
                break
            block = _shorten_block(fitted[index]["content"][position], _FIT_STUB_CHARS)
            if block is fitted[index]["content"][position]:
                continue
            before = _message_chars(fitted[index])
            blocks = list(fitted[index]["content"])
            blocks[position] = block
            fitted[index] = dict(fitted[index], content=blocks)
            total += _message_chars(fitted[index]) - before
    return total


def fit_history_to_window(messages, window, overhead_chars=0, cap_chars=None):
    """A copy of ``messages`` that fits a model with ``window`` tokens; ``messages`` itself when it already fits.

    Four steps, each taken only if the one before was not enough:
      1. every tool result is cut to half the room there is (never below ``_FIT_MIN_RESULT_CHARS``);
      2. whole earlier tasks are dropped from the front, always at a message the artist typed;
      3. tool results are shortened to ``_FIT_STUB_CHARS`` one at a time, oldest first;
      4. inside the task that is left, the oldest tool calls are dropped together with their results.
    A tool call is never separated from its result, the first message sent is one the artist typed
    whenever the conversation began with one, and the last message is never dropped. An unknown window
    (None, 0) with no ``cap_chars`` changes nothing. Nothing here raises on a malformed message."""
    budget = window_char_budget(window, overhead_chars, cap_chars)
    if budget is None or not isinstance(messages, list) or history_chars(messages) <= budget:
        return messages
    per_result = max(_FIT_MIN_RESULT_CHARS, budget // 2)
    fitted = [_shorten_results(m, per_result) for m in messages]
    if history_chars(fitted) <= budget:
        return fitted
    # 2. Earlier tasks go before anything in the current one is cut further.
    starts = [i for i, m in enumerate(fitted) if i > 0 and _is_typed(m)]
    sizes = [_message_chars(m) for m in fitted]
    remaining = sum(sizes)
    start = 0
    for candidate in starts:
        if remaining <= budget:
            break
        remaining -= sum(sizes[start:candidate])
        start = candidate
    fitted = fitted[start:]
    # 3. Then results become stubs, oldest first, the newest last.
    total = _stub_oldest_first(fitted, budget)
    # 4. Then the oldest call-and-result pairs of this task go.
    index = 1 if fitted and _is_typed(fitted[0]) else 0
    while total > budget and index + 2 < len(fitted):
        if _is_call(fitted[index]) and _is_answer(fitted[index + 1]):
            total -= _message_chars(fitted[index]) + _message_chars(fitted[index + 1])
            del fitted[index:index + 2]
        else:
            index += 1
    return fitted


# TT-1: a tool can succeed and still report that part of its work did not land.
# v5.95.0 taught 17 tools to say so, but most say it INSIDE a success payload,
# where an envelope-only check (isError) reads it as a clean result. These are
# the keys that carry such a miss. Each is tested for TRUTHINESS, not presence:
# an empty ``parms_missed`` is the claim that every guarded write landed
# (core/parm_report.py), and ``"cook_error": None`` is no error.
# ``material_error``: create/assign material named a material path that is not
# a Material prim on the stage (seat run 2026-12-09, handlers_material.py).
_MISS_TEXT_KEYS = ("cook_error", "settings_error", "background_error", "callback_error",
                   "material_error")
_MISS_LIST_KEYS = (("parms_missed", "parms missed"), ("inputs_missed", "inputs missed"),
                   ("handler_removal_errors", "handler removal errors"))
# Lists of per-item results that carry their own misses (batch COP cook, the
# progressive render's passes, tops_batch_cook's per-node entries under "nodes",
# handlers_tops/cook.py). ``None`` entries (a failed batch step) are skipped.
_MISS_NESTED_KEYS = ("results", "passes", "nodes")


def _join(value):
    if isinstance(value, (list, tuple, set)):
        return ", ".join(str(item) for item in value)
    return str(value)


def _receipt_misses(payload):
    """A parm-write receipt that did not cleanly land, named for the worker.

    ``write`` of ``partial`` or ``unknown`` means the scene may hold half the
    request; a ``readback`` of ``unknown`` means an applied write could not be
    verified, and ``mismatch`` means it took a different value. Each must reach
    the common warning policy rather than render as a clean panel "done". The
    receipt shape is ``parm_authored.PARM_WRITE_RECEIPT_SCHEMA``.
    """
    receipt = payload.get("receipt")
    if not isinstance(receipt, dict):
        return []
    misses = []
    write = receipt.get("write")
    if write in ("partial", "unknown"):
        error = receipt.get("error")
        detail = error.get("message") if isinstance(error, dict) else ""
        misses.append("write %s%s" % (write, ": " + detail if detail else ""))
    readback = receipt.get("readback")
    if isinstance(readback, dict):
        state = readback.get("state")
        if state == "unknown":
            misses.append("readback unknown")
        elif state == "mismatch":
            misses.append("readback mismatch")
    return misses


def _own_misses(payload):
    misses = _receipt_misses(payload)
    for key in _MISS_TEXT_KEYS:
        value = payload.get(key)
        if value:
            misses.append(_join(value))
    for key, label in _MISS_LIST_KEYS:
        value = payload.get(key)
        if value:
            misses.append("%s: %s" % (label, _join(value)))
    error = payload.get("error")
    error_text = error.strip() if isinstance(error, str) else ""
    if error_text:
        misses.append(error_text)
    if payload.get("status") == "error":
        detail = payload.get("message") or payload.get("errors")
        detail_text = _join(detail) if detail else ""
        # status=error alongside an 'error' string already named above is one miss.
        if not error_text:
            misses.append("status error" + (": " + detail_text if detail_text else ""))
    elif isinstance(payload.get("errors"), (list, tuple)):
        # synapse_batch keeps one slot per step: a clean batch is [None, None],
        # a failed step is a non-empty string in its slot.
        for i, step_error in enumerate(payload["errors"]):
            if isinstance(step_error, str) and step_error.strip():
                misses.append("step %d: %s" % (i, step_error.strip()))
    return misses


def result_misses(payload):
    """Name every miss a tool result reports inside a success, or ``[]``.

    A miss is: a truthy ``cook_error`` / ``settings_error`` /
    ``background_error`` / ``callback_error`` / ``material_error``; a non-empty ``parms_missed`` /
    ``inputs_missed`` / ``handler_removal_errors``; ``status == "error"``; a
    non-empty top-level ``error`` string; or a parm-write ``receipt`` whose
    write was ``partial``/``unknown`` or whose readback was ``unknown`` or
    ``mismatch``. Dict entries of a ``results`` or ``passes`` list are scanned
    the same way and named by their index. Any non-dict payload has no misses.
    """
    if not isinstance(payload, dict):
        return []
    misses = _own_misses(payload)
    for key in _MISS_NESTED_KEYS:
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        for index, item in enumerate(items):
            if isinstance(item, dict):
                misses.extend("%s[%d]: %s" % (key, index, miss) for miss in _own_misses(item))
    return misses
