"""What happened to a call, and what to do next (Level 1, M1). Pure: no hou, no Qt, no transport.

Every SYNAPSE tool call, on every route, ends in exactly one of seven outcomes
(claude/LEVEL1_BLUEPRINT.md, section 2):

  ok               it ran, and the result is attached
  refused          a rule stopped it before dispatch; the same call gets the same answer
  retryable        nothing ran, and the cause is passing; the client may send it once more
  unrecoverable    nothing can succeed until something outside the call changes
  needs_artist     it would run, but a person must act first
  unknown_outcome  it may have run; the reply was lost, invalid or late
  failed           it ran and failed

A stable ``code`` names the case for software (``session.expired``). ``message`` says what
happened in one sentence, ``next`` says what to do in plain words, and ``dispatched`` says whether
the call reached Houdini: "no", "yes" or "maybe". A read changes nothing, so a read that may have
run can still be ``retryable``; everything else that is ``retryable`` did not run.

On the wire (R-6): a tool call that does not end ``ok`` comes back as a tool result flagged
``isError``, as MCP specifies for tool failures. Its first text line is the outcome line,
``<outcome>: <message> Next: <next>``, and the whole object rides in ``_meta["synapse/outcome"]``.
JSON-RPC errors stay for protocol failures, and each carries its outcome in the error's ``data``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class Outcome(str, Enum):
    OK = "ok"
    REFUSED = "refused"
    RETRYABLE = "retryable"
    UNRECOVERABLE = "unrecoverable"
    NEEDS_ARTIST = "needs_artist"
    UNKNOWN_OUTCOME = "unknown_outcome"
    FAILED = "failed"


DISPATCHED = ("no", "yes", "maybe")

#: code -> (outcome, dispatched, next). The one vocabulary every route maps into.
CODES: Dict[str, Tuple[Outcome, str, str]] = {
    "session.expired": (Outcome.RETRYABLE, "no",
                        "Start a new MCP session and send the call again; the SYNAPSE panel does this by itself."),
    "session.missing": (Outcome.REFUSED, "no",
                        "Send initialize first, then send its Mcp-Session-Id header with every request."),
    "policy.read_only": (Outcome.REFUSED, "no",
                         "Unset SYNAPSE_MCP_READ_ONLY in Houdini's environment to allow changes."),
    "policy.safety_guard": (Outcome.REFUSED, "no",
                            "Change the request; the message names what the safety guard refused."),
    "policy.rbac": (Outcome.REFUSED, "no", "Ask a studio admin for a role that allows this command."),
    "request.invalid": (Outcome.REFUSED, "no", "Fix the request; the message names what is wrong with it."),
    "request.unknown_method": (Outcome.REFUSED, "no", "Use a method the SYNAPSE MCP server supports."),
    "tool.withheld": (Outcome.REFUSED, "no", "Do not ask for this tool again; use what the message names."),
    "request.unknown_tool": (Outcome.REFUSED, "no", "Use a tool from the tools/list response."),
    "server.busy": (Outcome.RETRYABLE, "no", "Wait a moment, then send it again."),
    "houdini.busy": (Outcome.RETRYABLE, "no",
                     "Wait for Houdini's cook or render to finish, then send it again."),
    "houdini.not_answering": (Outcome.NEEDS_ARTIST, "no",
                              "Check Houdini for an open dialog or a running cook, then send it again."),
    "houdini.not_reachable": (Outcome.UNRECOVERABLE, "no",
                              "Start Houdini, open the SYNAPSE panel and click Connect, then try again."),
    "bridge.unreachable": (Outcome.UNRECOVERABLE, "no",
                           "Click Connect in the SYNAPSE panel, then try again."),
    "transport.not_sent": (Outcome.RETRYABLE, "no", "Send it again."),
    "transport.read_retry": (Outcome.RETRYABLE, "maybe", "Send it again; a read changes nothing."),
    "transport.reply_lost": (Outcome.UNKNOWN_OUTCOME, "maybe",
                             "Check the scene before trying again; it may have run."),
    "transport.timeout": (Outcome.UNKNOWN_OUTCOME, "maybe",
                          "Houdini may still be working on it. Check the scene before trying again."),
    "scene.loading": (Outcome.RETRYABLE, "no",
                      "Wait for Houdini to finish loading the scene, then send it again."),
    "scene.undo_off": (Outcome.NEEDS_ARTIST, "no",
                       "Turn undo back on: run undoctrl on in Houdini's Textport, then send it again."),
    "scene.node_not_found": (Outcome.FAILED, "yes", "Check the node path, then try again."),
    "cook.error": (Outcome.FAILED, "yes", "Read the cook error on the node, fix it, then try again."),
    "tool.failed": (Outcome.FAILED, "yes", "Read the error; it names what failed."),
    "tool.internal": (Outcome.UNKNOWN_OUTCOME, "maybe",
                      "Check the scene before trying again; the call may have run in part."),
    # BRAINSTEM-4: a script stopped at its main-thread deadline. It ran (and may
    # have mutated) before it stopped, and the stop is not a rollback — the
    # scene has to be looked at, never blindly retried.
    "execution.deadline_exceeded": (Outcome.UNKNOWN_OUTCOME, "maybe",
                                    "Check the scene: the script was stopped part-way at its "
                                    "deadline and may have left partial changes."),
    "artist.approval_needed": (Outcome.NEEDS_ARTIST, "no",
                               "Approve it in the SYNAPSE panel, then send it again."),
    "cache.over_budget": (Outcome.NEEDS_ARTIST, "no",
                          "Approve it in the SYNAPSE panel, or reduce the frame range."),
    "cache.unknown_size": (Outcome.NEEDS_ARTIST, "no",
                           "Measure a few frames first, or approve it in the SYNAPSE panel."),
    "cache.insufficient_disk": (Outcome.REFUSED, "no",
                                "Choose a volume with room, or reduce the frame range."),
    "preflight.blocked": (Outcome.UNRECOVERABLE, "no",
                          "Fix the failing check named in the message, then try again."),
    "version.mismatch": (Outcome.UNRECOVERABLE, "no",
                         "Restart the MCP client or Houdini, whichever runs the older SYNAPSE, so both match."),
}

#: The codes whose ``next`` names a wait when the caller knows how long.
_WAITS = frozenset({"server.busy", "houdini.busy"})

#: The outcome codes that name a SERVICE-level failure: Houdini or the transport
#: failed, not the request. The transports' circuit breakers count these and only
#: these (R-015, BRAINSTEM-7); no user error carries one.
#:
#:   tool.failed                 SynapseServiceError's own code (core/errors.py):
#:                               Houdini unreachable, an execution/operation crash
#:   tool.internal               ExecutionAborted (a script raised SystemExit) and a
#:                               native (Rust) panic
#:   execution.deadline_exceeded a script stopped at its main-thread deadline
#:   transport.timeout           a mutating call's main-thread timeout (it may still run)
#:
#: ``transport.read_retry`` is deliberately absent: a READ that timed out changes
#: nothing, so it is a retry for the caller, not evidence of a service fault.
SERVICE_FAILURE_CODES = frozenset({
    "tool.failed",
    "tool.internal",
    "execution.deadline_exceeded",
    "transport.timeout",
})


def is_service_failure(outcome: Optional[Dict[str, Any]]) -> bool:
    """True when a failed reply names a service-level failure.

    Classification reads the machine-readable outcome a handler attached to its
    failed response (``handlers._failure_receipt_data`` ->
    ``SynapseResponse.data['outcome']``), never the error text: the same words
    can describe a caller's bad request or a dead Houdini. A reply with no
    attached outcome is UNCLASSIFIED and returns False -- absent evidence is not
    evidence of a service fault, so no breaker is ever tripped by a guess.
    """
    code = outcome.get("code") if isinstance(outcome, dict) else None
    return code in SERVICE_FAILURE_CODES


@dataclass(frozen=True)
class OutcomeInfo:
    """One call's outcome: what happened and what to do next."""

    outcome: Outcome
    code: str
    message: str
    next: str
    dispatched: str
    retry_after_s: Optional[float] = None
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def may_retry(self) -> bool:
        """Retryable, which means it did not run, or it is a read that changes nothing."""
        return self.outcome is Outcome.RETRYABLE

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "outcome": self.outcome.value,
            "code": self.code,
            "message": self.message,
            "next": self.next,
            "dispatched": self.dispatched,
        }
        if self.retry_after_s is not None:
            out["retry_after_s"] = self.retry_after_s
        if self.evidence:
            out["evidence"] = dict(self.evidence)
        return out


def info(code: str, message: str = "", *, retry_after_s: Optional[float] = None,
         evidence: Optional[Dict[str, Any]] = None, next_step: Optional[str] = None) -> OutcomeInfo:
    """The outcome for *code*. An unknown code is a programming error and raises KeyError."""
    outcome, dispatched, default_next = CODES[code]
    if retry_after_s is not None and code in _WAITS:
        default_next = "Wait %g s, then send it again." % retry_after_s
    return OutcomeInfo(outcome, code, message, next_step or default_next, dispatched,
                       retry_after_s, dict(evidence or {}))


def outcome_line(outcome: Optional[Dict[str, Any]], message: Optional[str] = None) -> str:
    """The first text line of a call that did not end ok: ``<outcome>: <message> Next: <next>``.

    *message* defaults to the outcome's own. The next step is left off when the message already
    says it, so a refusal that names its own fix does not repeat it. A message that already is
    an outcome line, as read-only mode's JSON-RPC message is, is not prefixed again. Without an
    outcome the message is returned as it is.
    """
    if not isinstance(outcome, dict) or not outcome.get("outcome"):
        return message or ""
    text = (outcome.get("message") or "") if message is None else message
    prefix = "%s:" % outcome["outcome"]
    if text == prefix or text.startswith(prefix + " "):
        line = text
    else:
        line = "%s %s" % (prefix, text) if text else prefix
    next_step = outcome.get("next") or ""
    if next_step and next_step not in text:
        line = "%s Next: %s" % (line, next_step)
    return line


def describe(outcome: Optional[Dict[str, Any]], message: str) -> str:
    """The message a client shows for a failure: its outcome line (see outcome_line)."""
    return outcome_line(outcome, message)


def tool_result(outcome: Any, result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The MCP tool result for *outcome* (an OutcomeInfo or its dict).

    Flagged ``isError`` unless the outcome is ok, as MCP specifies for tool failures. The first
    content item is the outcome line. The non-text content of *result*, an image say, follows it;
    the text of *result* is the message the line already carries. The whole outcome object rides
    in ``_meta["synapse/outcome"]`` for software.
    """
    data = outcome.to_dict() if isinstance(outcome, OutcomeInfo) else dict(outcome)
    content: List[Dict[str, Any]] = [{"type": "text", "text": outcome_line(data)}]
    if isinstance(result, dict):
        content.extend(item for item in result.get("content") or ()
                       if isinstance(item, dict) and item.get("type") != "text")
    return {"content": content, "isError": data.get("outcome") != Outcome.OK.value,
            "_meta": {"synapse/outcome": data}}


def for_bad_arguments(exc: BaseException) -> OutcomeInfo:
    """The outcome when a tool's arguments cannot be turned into a request. Nothing was sent."""
    if isinstance(exc, KeyError):
        message = "Missing argument %s" % exc
    else:
        message = str(exc) or type(exc).__name__
    return info("request.invalid", message)


def attached(exc: BaseException) -> Optional[Dict[str, Any]]:
    """The outcome object an exception carries on ``.outcome``, or None."""
    found = getattr(exc, "outcome", None)
    return found if isinstance(found, dict) and found.get("outcome") else None


def with_failure_outcome(data: Any, error: Optional[str]) -> Any:
    """A failed WebSocket response's data, with the outcome it carries.

    A site that knows its case sets ``data["outcome"]`` itself. Otherwise the data says it: a
    read-only refusal carries ``read_only_mode``, a busy server ``retry_after``. Anything else is a
    handler that ran and failed. Data that is not a dict (or None) is left as it is.
    """
    if data is not None and not isinstance(data, dict):
        return data
    data = dict(data or {})
    if isinstance(data.get("outcome"), dict):
        return data
    message = error or ""
    if data.get("read_only_mode"):
        data["outcome"] = info("policy.read_only", message).to_dict()
    elif "retry_after" in data:
        try:
            wait = float(data["retry_after"])
        except (TypeError, ValueError):
            wait = None
        data["outcome"] = info("server.busy", message, retry_after_s=wait).to_dict()
    else:
        data["outcome"] = info("tool.failed", message).to_dict()
    return data


def for_exception(exc: BaseException) -> Optional[OutcomeInfo]:
    """The outcome an exception class declares through ``outcome_code``, or None."""
    code = getattr(exc, "outcome_code", None)
    if isinstance(code, str) and code in CODES:
        return info(code, str(exc))
    return None


# ---------------------------------------------------------------------------
# The error line as a model reads it (the SYNAPSE panel's worker)
# ---------------------------------------------------------------------------
#
# 47 failed calls on the 5.105.6 seat run (2026-12-09): every one ended with the
# tool.failed default next step, which says nothing the message did not; many
# said "Nothing was written." and then "Nothing was changed."; a set_parm on
# 'bypass' or 'display' said only that no such parameter exists. The MCP wire
# keeps the outcome line as R-6 specifies; ``model_error_text`` is the copy a
# model is handed.

#: The tool.failed default next step: generic, so a model's copy leaves it off.
GENERIC_NEXT = CODES["tool.failed"][2]

_NOTHING_RE = None
_FLAG_RE = None
_LIST_RE = None

#: Names a model tries for node flags -> the flag's name in set_parm's ``flags``.
FLAG_ALIASES = {
    "bypass": "bypass", "bypassed": "bypass", "bypassflag": "bypass", "bypass_flag": "bypass",
    "display": "display", "displayflag": "display", "display_flag": "display",
    "render": "render", "renderflag": "render", "render_flag": "render",
    "template": "template", "templateflag": "template", "template_flag": "template",
}

#: Where a flag is read back: synapse_inspect_node's ``issues`` block.
_FLAG_READ_KEYS = {"bypass": "bypass", "display": "display_flag", "render": "render_flag"}


def _patterns():
    import re
    global _NOTHING_RE, _FLAG_RE, _LIST_RE
    if _NOTHING_RE is None:
        _NOTHING_RE = re.compile(r"\s*Nothing was (?:written|changed|created)\.")
        _FLAG_RE = re.compile(r"Couldn't find parameter '([A-Za-z_]+)' on (\S+)")
        _LIST_RE = re.compile(
            r"(Similar parameters: |similar: |Closest real types: |closest real types: |"
            r"Children at that path: )([^'.;]*?)(?=(?:'|\. |\.$| -- |;|$))")
    return _NOTHING_RE, _FLAG_RE, _LIST_RE


def flag_hint(name: str, node: str = "", reading: bool = False) -> str:
    """The sentence for a parm miss whose name is a node flag, or ""."""
    flag = FLAG_ALIASES.get((name or "").lower())
    if not flag:
        return ""
    node_part = '"node": "%s", ' % node.rstrip(".,") if node else ""
    write = ('set it with houdini_set_parm {%s"flags": {"%s": true}}, which reads the flag back'
             % (node_part, flag))
    read_key = _FLAG_READ_KEYS.get(flag)
    read = ("read it from synapse_inspect_node's issues.%s" % read_key) if read_key else ""
    if reading and read:
        return "'%s' is a node flag, not a parameter: %s, or %s." % (name, read, write)
    return "'%s' is a node flag, not a parameter: %s." % (name, write)


def _dedupe_nothing(text: str) -> str:
    nothing, _, _ = _patterns()
    seen = []

    def keep(match):
        if seen:
            return ""
        seen.append(match.group(0))
        return match.group(0)
    return nothing.sub(keep, text)


def _fit(text: str, limit: int) -> str:
    """``text`` within ``limit`` chars: later sentences go first, then items
    of a similar-names list from its end (never part of a name), then the
    head is cut at a word."""
    if len(text) <= limit:
        return text
    _, _, listed = _patterns()
    match = listed.search(text)
    if match:
        head, marker = text[:match.start()], match.group(1)
        items = [i.strip() for i in match.group(2).split(",") if i.strip()]
        tail = text[match.end():]
        # Drop tail sentences after the list, keeping a closing quote.
        close = "'" if tail.startswith("'") else ""
        nothing = "Nothing was written." if "Nothing was written." in tail else ""

        def build(n, with_tail):
            shown = ", ".join(items[:n])
            if n < len(items):
                shown += ", \u2026%d more" % (len(items) - n)
            end = tail if with_tail else (close + (" " + nothing if nothing else ""))
            return head + marker + shown + end
        for with_tail in (True, False):
            for n in range(len(items), 0, -1):
                candidate = build(n, with_tail)
                if len(candidate) <= limit:
                    return candidate
        text = build(1, False)
        if len(text) <= limit:
            return text
    cut = text[:limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut + "\u2026"


def model_error_text(text: str, limit: Optional[int] = None, reading: bool = False) -> str:
    """A failed call's text as the model is handed it.

    Leaves off the generic tool.failed next step and the "Bridge:" transport
    prefix, says "Nothing was written/changed" once, names the flag route when
    the missing parameter is a node flag (``reading``: the call was a read),
    and fits ``limit`` characters when one is given, keeping the similar-names
    list. A specific next step from any other code is kept."""
    if not isinstance(text, str):
        return text
    out = text.replace(" Next: " + GENERIC_NEXT, "").replace("Next: " + GENERIC_NEXT, "")
    out = out.replace(": Bridge: ", ": ", 1)
    if out.startswith("Bridge: "):
        out = out[len("Bridge: "):]
    out = _dedupe_nothing(out).strip()
    _, flag, _ = _patterns()
    match = flag.search(out)
    if match and "is a node flag, not a parameter" not in out:
        hint = flag_hint(match.group(1), match.group(2), reading)
        if hint:
            head = out.rstrip()
            out = "%s%s %s" % (head, "" if head.endswith((".", "?", "!")) else ".", hint)
            if limit and len(out) > limit:
                # The flag route is the useful part; the miss itself is short.
                out = "%s. %s" % (match.group(0), hint)
    # Only a plain failure is cut. Every other class (unknown_outcome,
    # retryable, a refusal, a worker denial, the retry breaker) ends in what
    # to do next, often "check the scene before trying again".
    if limit and len(out) > limit and out.startswith(Outcome.FAILED.value + ":"):
        ends = []
        at = out.rfind(" Next: ")
        if at > 0:
            # A specific next step is kept whole, at the end.
            ends.append(out[at + 1:])
            out = out[:at]
        nothing, _, _ = _patterns()
        said = nothing.search(out)
        if said:
            # "Nothing was written." is kept whole, before it.
            ends.insert(0, said.group(0).strip())
            out = nothing.sub("", out).rstrip()
        tail = " ".join(ends)
        room = limit - (len(tail) + 1 if tail else 0)
        out = _fit(out, max(room, 40))
        if tail:
            out = "%s %s" % (out, tail)
    return out
