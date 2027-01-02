"""capability_view - what the panel SAYS, matched to what SYNAPSE can DO.

Five display rules, one module, no Qt and no ``hou`` (every rule tests
headless; the panel supplies the labels and menus):

1. ``turn_row`` / ``scene_readback`` - the line under a finished reply, from
   the worker's ``last_turn_check`` (tool results only) plus a read-back of
   the scene on the UI thread (nodes still there, parms as set). It names
   what it checked against and never says "verified".
2. (declined: palette row availability)
3. (declined: the working line) ``tool_words`` remains for the turn row;
   ``detail_path`` is kept but has no caller left.
4. (declined: the context line)

Law 4 (unmeasured renders UNKNOWN): every function returns ``None`` or an
empty string when its input is missing, never a guessed figure.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


# ---------------------------------------------------------------------------
# 1 · the turn check (worker.last_turn_check + a scene read-back)
# ---------------------------------------------------------------------------

TURN_STATES = ("changed", "unchanged", "failed", "stopped")

_STOP_WORDS = {
    "artist": "Stopped by you",
    "no_progress": "Stopped: no progress",
    "cut": "Stopped: the model's replies kept getting cut off",
    "rounds_cap": "Stopped at the round limit",
    "time_cap": "Stopped at the time limit",
    "token_cap": "Stopped at the token limit",
    "error": "Stopped on an error",
}

CHECKED_CALLS = "Counted from the tool calls, not the reply's words"
CHECKED_SCENE = "Edits read back from the scene, not the reply's words"

# Read-back budget: the row is drawn on the UI thread, so the scene half
# stops early (what it did not reach is "not compared", never a verdict).
READBACK_PATHS = 100
READBACK_SETS = 50
READBACK_SECONDS = 0.05
FLOAT_TOL = 1e-4


def turn_check(record):
    """The worker's ``last_turn_check`` if it is one this panel can read
    (version 1, a known state), else ``None``."""
    if not isinstance(record, dict) or record.get("version") != 1:
        return None
    if record.get("state") not in TURN_STATES:
        return None
    return record


def _paths(values):
    return [v for v in (values or ()) if isinstance(v, str) and v.startswith("/")]


class _NotCompared(Exception):
    pass


def _same(want, got):
    if isinstance(want, str) and isinstance(got, (int, float)) and not isinstance(got, bool):
        try:
            want = float(want)          # a model often sends "5" for a float parm
        except ValueError:
            raise _NotCompared()
    if isinstance(want, bool) or isinstance(got, bool):
        return int(want) == int(got)
    if isinstance(want, (int, float)) and isinstance(got, (int, float)):
        return abs(float(want) - float(got)) <= FLOAT_TOL * max(1.0, abs(float(want)))
    if isinstance(want, (list, tuple)) and isinstance(got, (list, tuple)):
        return len(want) == len(got) and all(_same(a, b) for a, b in zip(want, got))
    if isinstance(want, str) and isinstance(got, str):
        return want == got
    raise _NotCompared()


def _no_value_errors():
    """What a parm read raises for "no value here": hou.OperationFailed in
    Houdini (no expression, not a string parm), RuntimeError from the test
    fake. hou is imported lazily, so this module stays importable without it."""
    try:
        import hou
        failed = getattr(hou, "OperationFailed", None)
    except ImportError:
        failed = None
    if isinstance(failed, type) and issubclass(failed, BaseException):
        return (failed, RuntimeError)
    return (RuntimeError,)


def _readback_errors(hou_mod):
    """What one read-back entry may raise and still count as "not compared":
    any hou error (hou.Error is the base of OperationFailed and
    ObjectWasDeleted), and a value the comparison cannot handle."""
    base = getattr(hou_mod, "Error", None)
    extra = (base,) if isinstance(base, type) and issubclass(base, BaseException) else ()
    return extra + _no_value_errors() + (AttributeError, TypeError, ValueError, LookupError)


def _read_parm(node, name, want):
    """The parm's current value in a shape comparable to ``want``, or raise
    _NotCompared when a fair comparison is not possible."""
    parm = node.parm(name)
    if parm is None:
        tup = getattr(node, "parmTuple", lambda _n: None)(name)
        if tup is None or not isinstance(want, (list, tuple)):
            raise _NotCompared()
        return list(tup.eval())
    if parm.isLocked():
        raise _NotCompared()
    try:
        parm.expression()
        raise _NotCompared()            # driven by an expression
    except _NotCompared:
        raise
    except _no_value_errors():
        pass                             # no expression: hou's normal answer, not an error
    if isinstance(want, str):
        items = tuple(parm.menuItems() or ())
        got = parm.evalAsString()
        if items and want != got and want in tuple(parm.menuLabels() or ()):
            raise _NotCompared()        # a label where the menu keeps a token
        if not items:
            try:
                raw = parm.unexpandedString()
            except _no_value_errors():
                return got               # not a string parm: the evaluated string
            if raw == want:
                return raw
        return got
    return parm.eval()


def _last_per_parm(entries):
    """One entry per (node, parm), the LAST one written, in first-seen order.
    The scene holds one value per parm: a set the turn wrote over is not
    compared again (rows=1 then rows=3 is not "rows set to 1, reads 3"), and
    the same parm tried twice is one row, not two."""
    order, last = [], {}
    for entry in entries:
        key = (entry.get("node"), entry.get("parm"))
        try:
            hash(key)
        except TypeError:
            key = (repr(key[0]), repr(key[1]))
        if key not in last:
            order.append(key)
        last[key] = entry
    return [last[k] for k in order]


def scene_readback(record, hou_mod, clock=None):
    """The scene half, run on the UI thread when the row is drawn.

    Returns ``{"missing": [paths], "differs": [(node, parm, want, got)],
    "not_compared": int, "complete": bool}``. Every path in ``made`` and
    ``changed`` must still exist; every ``set`` entry is read back. Anything
    that cannot be compared fairly, or that the time budget did not reach, is
    counted as not compared, never as differing. Raises nothing the caller
    has to fear: an exception inside is the caller's cue for the calls-only
    row, so it is allowed to propagate."""
    import time
    clock = clock or time.monotonic
    deadline = clock() + READBACK_SECONDS
    out = {"missing": [], "differs": [], "not_compared": 0, "complete": True}
    seen = []
    for path in _paths(record.get("made")) + _paths(record.get("changed")):
        if path not in seen:
            seen.append(path)
    for path in seen[:READBACK_PATHS]:
        if clock() > deadline:
            out["complete"] = False
            break
        if hou_mod.node(path) is None:
            out["missing"].append(path)
    if len(seen) > READBACK_PATHS:
        out["complete"] = False
    sets = _last_per_parm([e for e in (record.get("set") or ()) if isinstance(e, dict)])
    for i, entry in enumerate(sets[:READBACK_SETS]):
        if clock() > deadline:
            out["complete"] = False
            out["not_compared"] += len(sets[:READBACK_SETS]) - i
            break
        node_path, name = entry.get("node"), entry.get("parm")
        if not (isinstance(node_path, str) and isinstance(name, str)):
            out["not_compared"] += 1
            continue
        node = hou_mod.node(node_path)
        if node is None:
            if node_path not in out["missing"]:
                out["missing"].append(node_path)
            continue
        want = entry.get("value")
        try:
            got = _read_parm(node, name, want)
            if not _same(want, got):
                out["differs"].append((node_path, name, want, got))
        except _NotCompared:
            out["not_compared"] += 1
        except _readback_errors(hou_mod) as exc:
            # Unreadable here: not compared, never a difference.
            logger.debug("read-back of %s %s not compared: %s", node_path, name, exc)
            out["not_compared"] += 1
    return out


def _n(word, count):
    return "%d %s%s" % (count, word, "" if count == 1 else "s")


def _failure_words(entry):
    tool = tool_words(entry.get("tool")) or "a call"
    node = entry.get("node") or ""
    why = str(entry.get("why") or "").strip()
    text = tool[:1].upper() + tool[1:] + (" on %s" % node if node else "") + " failed"
    return text + (": %s" % why[:120] if why else "")


def net_changes(record):
    """The nodes a checked turn left made or changed: the distinct paths in
    ``made`` and ``changed``. The receipt badge counts this, so it agrees
    with the line beside it; a create and a set on one node is one change."""
    seen = []
    for path in _paths(record.get("made")) + _paths(record.get("changed")):
        if path not in seen:
            seen.append(path)
    return len(seen)


_CREATED_NAME = re.compile(r'"name"\s*:\s*"([A-Za-z0-9_.\-]{1,80})"')


def _round_trip(credit):
    """The node paths a turn created and then deleted, or None when its
    calls are not only that.

    Decided by paths, in call order: a create counts only as a
    houdini_create_node whose summary names both ``parent`` and ``name``
    (its path is parent/name); every delete must hit a path created earlier
    in the turn, or one under it; every created path must be taken by such a
    delete. Anything else (another tool, a summary cut short, a delete of a
    node the turn did not make, a node Houdini renamed) is None."""
    created, deleted = [], []
    for entry in credit or ():
        try:
            _kind, tool, detail = entry
        except (TypeError, ValueError):
            return None
        tool = str(tool or "")
        path = detail_path(detail)
        if tool == "houdini_create_node":
            name = _CREATED_NAME.search(detail) if isinstance(detail, str) else None
            if not (path and name and '"parent"' in detail):
                return None
            created.append(path.rstrip("/") + "/" + name.group(1))
        elif tool == "houdini_delete_node":
            if not path or not any(path == c or path.startswith(c + "/") for c in created):
                return None
            deleted.append(path)
        else:
            return None
    if not created:
        return None
    if not all(any(c == d or c.startswith(d + "/") for d in deleted) for c in created):
        return None
    return created


def _net_zero_words(credit):
    """The line for an "unchanged" record whose turn still ran successful
    scene-changing calls (``credit``: ("DECISION", tool, detail) rows).

    "Made and removed" only when _round_trip proves, by path, that the turn
    deleted exactly the nodes it created. Any other call (a delete of a node
    that was already there, a render, a USD edit) is one the check does not
    follow: the line says so, never "no changes" and never "as it was". Its
    tone is muted, as nothing failed."""
    calls = [e for e in (credit or ()) if isinstance(e, (list, tuple)) and len(e) == 3]
    if not calls:
        return None
    made = _round_trip(calls)
    if made:
        return ("SYNAPSE made and removed %s; the scene is as it was"
                % _n("node", len(made)), "muted")
    return ("SYNAPSE ran %s the check does not follow"
            % _n("scene-changing call", len(calls)), "muted")


def turn_row(record, readback=None, credit=None, warned=0):
    """The receipt line for a checked turn, as ``(text, tone, extra_rows)``.

    ``extra_rows`` are ``(path, words)`` rows for the receipt list (missing
    nodes, differing parms, failures beyond the first). Never "verified":
    the source line names what the check compared against.

    ``credit`` (optional) is the turn's successful scene-changing calls, as
    ("DECISION", tool, detail) rows. On an "unchanged" record it keeps the
    line from saying "no changes" when calls did run (_net_zero_words).

    ``warned`` is the count of scene-changing calls that ran but reported
    problems (missed parms, cook errors): the record has no field for them,
    so the panel passes its dispatch-log count."""
    state = record.get("state")
    source = CHECKED_SCENE if readback is not None else CHECKED_CALLS
    parts, tone, rows = [], "ok", []
    made, changed = _paths(record.get("made")), _paths(record.get("changed"))
    failed = [f for f in (record.get("failed") or ()) if isinstance(f, dict)]
    # A transport failure after dispatch is not evidence of a failed edit.
    # Keep other call failures and observations, but never certify the turn.
    unknown = [f for f in failed if f.get("unconfirmed") is True]
    failed = [f for f in failed if f.get("unconfirmed") is not True]
    landed = [e for e in (record.get("landed_differently") or ()) if isinstance(e, dict)]
    # One row per (node, parm), and one count: the scene read-back speaks for
    # a parm when it has it (what the scene holds now); the calls' own
    # read-back speaks for the rest. Each value is counted once, in the
    # phrase beside its row, so the counts add up to the value rows.
    differs = []
    if readback is not None:
        differs = [{"node": d[0], "parm": d[1], "want": d[2], "got": d[3]}
                   for d in (readback.get("differs") or ())
                   if isinstance(d, (list, tuple)) and len(d) == 4]
        differs = _last_per_parm(differs)
    spoken = {(d["node"], d["parm"]) for d in differs}
    landed_rows = [e for e in _last_per_parm(landed)
                   if (e.get("node"), e.get("parm")) not in spoken]
    if state == "stopped":
        parts.append(_STOP_WORDS.get(record.get("stop_reason"), "Stopped"))
        tone = "warn"
    elif state == "failed":
        if failed or not unknown:
            parts.append(_failure_words(failed[0]) if failed else "SYNAPSE's calls failed")
        tone = "warn"
    elif state == "unchanged" and landed:
        # A write ran but read back something else: not "no changes".
        parts.append("SYNAPSE's changes did not land as asked")
        tone = "warn"
    elif state == "unchanged" and not unknown and not record.get("retry_blocked"):
        if record.get("held"):
            text, tone = "No changes yet: SYNAPSE waits for your answer", "muted"
        elif failed or warned:
            text, tone = "No changes confirmed. Check the scene.", "warn"
        else:
            words = _net_zero_words(credit)
            text, tone = words or ("SYNAPSE made no changes this turn", "muted")
        parts.append(text)
    if state in ("changed", "stopped", "failed") and (made or changed):
        counts = []
        if made:
            counts.append("%d made" % len(made))
        extra = [p for p in changed if p not in made]
        if extra:
            counts.append("%d changed" % len(extra))
        parts.append(", ".join(counts) + (" before the stop" if state == "stopped" else ""))
    if state == "stopped":
        parts.append("the request is not finished")
    if landed_rows:
        # From the calls' own read-back (turn_check._set_entries): what the
        # parm held right after the write, not what was asked.
        parts.append("%s landed differently" % _n("value", len(landed_rows)))
        tone = "warn"
        rows += [(e.get("node") or "", "%s asked %s, landed %s" % (
            e.get("parm"), _short(e.get("asked")), _short(e.get("landed")))) for e in landed_rows]
    if readback is not None:
        if readback.get("missing"):
            parts.append("%s not in the scene" % _n("node", len(readback["missing"])))
            tone = "warn"
            rows += [(p, "not in the scene") for p in readback["missing"]]
        if differs:
            parts.append("%s not as set" % _n("value", len(differs)))
            tone = "warn"
            rows += [(d["node"], "%s set to %s, reads %s" % (
                d["parm"], _short(d["want"]), _short(d["got"]))) for d in differs]
        if readback.get("not_compared"):
            parts.append("%d not compared" % readback["not_compared"])
    for f in failed[1 if state == "failed" else 0:]:
        rows.append((f.get("node") or "", _failure_words(f)))
    if failed and state != "failed":
        parts.append("%s failed" % _n("call", len(failed)))
        tone = "warn"
    if record.get("held") and state != "unchanged":
        parts.append("one change waits for your answer")
    claims = record.get("unbacked")
    if claims:
        # reply_findings keys: each says a different thing about the reply.
        if not isinstance(claims, dict) or claims.get("unbacked"):
            if isinstance(claims, dict) and claims.get("uncertain_actions"):
                parts.append("the reply also claims work no call did (%s)" %
                             ", ".join(claims["unbacked"]))
            else:
                parts.append("the reply claims work no call did")
        if isinstance(claims, dict) and (claims.get("tuples") or claims.get("display")):
            parts.append("the reply's values differ from what the calls read back")
        if isinstance(claims, dict) and claims.get("render_running"):
            parts.append("the reply says a render was made; it was still running")
        if isinstance(claims, dict) and claims.get("already_unread"):
            parts.append("the reply says it was already so; nothing read it")
        if isinstance(claims, dict) and claims.get("unsaved"):
            parts.append("the reply says it was saved; nothing confirms that")
        if isinstance(claims, dict) and claims.get("done_after_error"):
            parts.append("the reply says done; the last change failed")
        tone = "warn"
    if isinstance(warned, int) and warned > 0:
        parts.append("%s reported problems" % _n("call", warned))
        tone = "warn"
    if record.get("retry_blocked"):
        parts.append("Retry blocked before dispatch. Check the original move in Houdini.")
        tone = "warn"
    if unknown:
        parts.insert(0, "Edit unconfirmed." if record.get("retry_blocked") else
                     "Edit unconfirmed. Check the scene before retrying.")
        for entry in unknown:
            reading = entry.get("later_read")
            if (isinstance(reading, dict) and isinstance(reading.get("parm"), str)
                    and type(reading.get("value")) in (int, float)
                    and float("-inf") < reading["value"] < float("inf")):
                parts.append("Later read of %s %s returned %s" % (
                    entry.get("node"), reading["parm"], reading["value"]))
        rows.extend((f.get("node") or "", (tool_words(f.get("tool")) or "edit") + " unconfirmed")
                    for f in unknown)
        tone = "warn"
    elif not record.get("retry_blocked"):
        parts.append(source)
    return (" · ".join(parts), tone, rows)


def _short(value):
    text = json_safe(value)
    return text if len(text) <= 24 else text[:23] + "…"


def json_safe(value):
    if isinstance(value, float):
        return "%g" % value
    if isinstance(value, (list, tuple)):
        return "(" + ", ".join(json_safe(v) for v in value) + ")"
    return str(value)


def no_change_line(failed=0, warned=0):
    """The receipt line for a turn with no successful scene-changing call,
    as ``(text, tone)``. Always shown, so the artist learns one place to look.

    It speaks only for SYNAPSE's own calls (the dispatch log), never for what
    the artist did, and never reads the reply's wording.

    * nothing attempted -> "SYNAPSE made no changes this turn" (tone muted)
    * scene-changing calls that failed
      -> "No changes confirmed · 2 attempts failed" (tone warn): the case
      most likely to sit under a reply that claims success
    * calls that ran but reported misses may have written part of the work,
      so they are never called "no changes"
      -> "No changes confirmed · 1 call reported problems" (tone warn)
    """
    failed = _count(failed) or 0
    warned = _count(warned) or 0
    if warned:
        text = "No changes confirmed · %d call%s reported problems" % (
            warned, "" if warned == 1 else "s")
        if failed:
            text += " · %d failed" % failed
        return (text, "warn")
    if failed:
        return ("No changes confirmed · %d attempt%s failed. Check the scene."
                % (failed, "" if failed == 1 else "s"), "warn")
    return ("SYNAPSE made no changes this turn", "muted")


# ---------------------------------------------------------------------------
# 3 · tool words and paths (the working line was declined)
# ---------------------------------------------------------------------------

# Tool -> what the artist sees it doing. Unlisted tools read as their name
# without the prefix, so a new tool is never invisible.
_TOOL_WORDS = {
    "houdini_set_parm": "setting parameters",
    "houdini_set_parms": "setting parameters",
    "houdini_get_parm": "reading parameters",
    "houdini_create_node": "creating nodes",
    "houdini_connect_nodes": "wiring nodes",
    "houdini_layout_network": "laying out the network",
    "houdini_configure_light_linking": "linking lights",
    "synapse_inspect_scene": "reading the scene",
    "synapse_inspect_node": "reading a node",
    "houdini_dive": "following a value through the scene",
    "synapse_solaris_build_graph": "building a network",
    "synapse_light_by_role": "lighting",
    "synapse_place_camera": "framing the shot",
    "synapse_place_light": "placing a light",
    "synapse_sim_cache": "caching a sim",
    "synapse_add_explode_control": "adding an explode control",
    "synapse_recall": "recalling project memory",
    "synapse_search": "searching project memory",
    "synapse_decide": "recording a decision",
    "synapse_knowledge_lookup": "looking up Houdini docs",
}

_PATH = re.compile(r'"(?:node|path|node_path|parent|target|prim_path)"\s*:\s*"(/[^"]{1,120})"')
_PREFIX = re.compile(r"^(?:houdini_|synapse_)")


def tool_words(name):
    if not isinstance(name, str) or not name:
        return ""
    return _TOOL_WORDS.get(name) or _PREFIX.sub("", name).replace("_", " ")


def detail_path(detail):
    """The first node path in a tool's (possibly truncated) JSON summary."""
    if not isinstance(detail, str):
        return None
    m = _PATH.search(detail)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# 4 · the chat view of a stored conversation
# ---------------------------------------------------------------------------

REPLAY_TURNS = 20
_CONTEXT_PREFIX = re.compile(r"^\[Context: [^\]\n]*\]\n")


def _assistant_text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    return "\n\n".join(str(b.get("text") or "").strip() for b in content
                       if isinstance(b, dict) and b.get("type") == "text"
                       and str(b.get("text") or "").strip())


def model_of(message):
    """The model that wrote a stored reply, or None for one saved without a name."""
    from synapse.panel.history_view import MODEL_KEY
    name = message.get(MODEL_KEY) if isinstance(message, dict) else None
    return name if isinstance(name, str) and name else None


def history_for_view(messages, max_turns=REPLAY_TURNS, named=False):
    """What the chat view shows of a stored conversation, as
    ``(rows, shown, total)``: ``rows`` are ``("user" | "synapse", text)`` in
    order; ``shown`` is how many stored messages the rows cover (from the cut
    to the end) and ``total`` how many the model holds. The artist's own
    messages, SYNAPSE's text and the lines shown under a message
    (history_view.LINES_KEY; ``"panel"`` rows are the panel's own) are shown; tool calls, tool results and status
    lines SYNAPSE wrote for the model are not (they never were). With more
    than ``max_turns`` typed messages, the view starts at the
    ``max_turns``-th last one, and the caller must say so. ``named`` adds a third
    value to each row: the model that wrote it, or None."""
    from synapse.panel.history_view import _is_typed, _typed_text, lines_of
    stored = [m for m in (messages or ()) if isinstance(m, dict)]
    total = len(stored)
    typed = [i for i, m in enumerate(stored) if _is_typed(m)]
    start = typed[-max_turns] if len(typed) > max_turns else 0
    rows = []
    for message in stored[start:]:
        if _is_typed(message):
            text = _CONTEXT_PREFIX.sub("", _typed_text(message)).strip()
            if text:
                rows.append(("user", text) + ((None,) if named else ()))
        if not _is_typed(message) and message.get("role") == "assistant":
            text = "\n\n".join(filter(None, [_assistant_text(message)] + [
                line["text"].strip() for line in lines_of(message) if line.get("by") not in ("panel", "ask")]))
            if text:
                rows.append(("synapse", text) + ((model_of(message),) if named else ()))
        else:       # nothing was said before the line
            rows.extend(("synapse", line["text"].strip()) + ((None,) if named else ())
                        for line in lines_of(message) if line.get("by") not in ("panel", "ask"))
        rows.extend(("panel" if line["by"] == "panel" else "synapse", line["text"].strip()) + ((None,) if named else ())
                    for line in lines_of(message) if line.get("by") in ("panel", "ask"))
    return rows, total - start, total


def history_cut_line(shown, total):
    """The line the view must carry when it shows less than the model holds."""
    if shown >= total:
        return ""
    return ("Showing the last %d of %d messages. The model holds all %d."
            % (shown, total, total))
