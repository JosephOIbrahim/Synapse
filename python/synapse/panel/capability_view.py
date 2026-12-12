"""capability_view - what the panel SAYS, matched to what SYNAPSE can DO.

Five display rules, one module, no Qt and no ``hou`` (every rule tests
headless; the panel supplies the labels and menus):

1. ``turn_row`` / ``scene_readback`` - the line under a finished reply, from
   the worker's ``last_turn_check`` (tool results only) plus a read-back of
   the scene on the UI thread (nodes still there, parms as set). It names
   what it checked against and never says "verified".
2. ``row_availability`` - whether a command row's tool can run for the panel's
   worker: refused by the worker policy (every model), or off the roster the
   current model was last given (a small window gets the short roster).
3. ``step_line`` - the working line: round, what the model is doing in the
   artist's words, how many calls of that kind, and where.
4. ``context_line`` - how full the model's window was on its last call, from
   the provider's own figures only (UNKNOWN stays empty), and when to start
   a new conversation.
5. ``remember_roster`` / ``roster_for`` - the roster the worker last
   advertised per (provider, model), so the palette can tell before a send.

Law 4 (unmeasured renders UNKNOWN): every function returns ``None`` or an
empty string when its input is missing, never a guessed figure.
"""

from __future__ import annotations

import logging
import re
import threading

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

CHECKED_CALLS = "Checked against this turn's calls"
CHECKED_SCENE = "Checked against this turn's calls and the scene"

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
    sets = [e for e in (record.get("set") or ()) if isinstance(e, dict)]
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


def turn_row(record, readback=None):
    """The receipt line for a checked turn, as ``(text, tone, extra_rows)``.

    ``extra_rows`` are ``(path, words)`` rows for the receipt list (missing
    nodes, differing parms, failures beyond the first). Never "verified":
    the source line names what the check compared against."""
    state = record.get("state")
    source = CHECKED_SCENE if readback is not None else CHECKED_CALLS
    parts, tone, rows = [], "ok", []
    made, changed = _paths(record.get("made")), _paths(record.get("changed"))
    failed = [f for f in (record.get("failed") or ()) if isinstance(f, dict)]
    landed = [e for e in (record.get("landed_differently") or ()) if isinstance(e, dict)]
    if state == "stopped":
        parts.append(_STOP_WORDS.get(record.get("stop_reason"), "Stopped"))
        tone = "warn"
    elif state == "failed":
        parts.append(_failure_words(failed[0]) if failed else "SYNAPSE's calls failed")
        tone = "warn"
    elif state == "unchanged" and landed:
        # A write ran but read back something else: not "no changes".
        parts.append("SYNAPSE's changes did not land as asked")
        tone = "warn"
    elif state == "unchanged":
        parts.append("SYNAPSE made no changes this turn")
        tone = "muted"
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
    if landed:
        # From the calls' own read-back (turn_check._set_entries): what the
        # parm held right after the write, not what was asked.
        parts.append("%s landed differently" % _n("value", len(landed)))
        tone = "warn"
        rows += [(e.get("node") or "", "%s asked %s, landed %s" % (
            e.get("parm"), _short(e.get("asked")), _short(e.get("landed")))) for e in landed]
    if readback is not None:
        if readback.get("missing"):
            parts.append("%s not in the scene" % _n("node", len(readback["missing"])))
            tone = "warn"
            rows += [(p, "not in the scene") for p in readback["missing"]]
        if readback.get("differs"):
            parts.append("%s not as set" % _n("value", len(readback["differs"])))
            tone = "warn"
            rows += [(node, "%s set to %s, reads %s" % (parm, _short(want), _short(got)))
                     for node, parm, want, got in readback["differs"]]
        if readback.get("not_compared"):
            parts.append("%d not compared" % readback["not_compared"])
    for f in failed[1 if state == "failed" else 0:]:
        rows.append((f.get("node") or "", _failure_words(f)))
    if failed and state != "failed":
        parts.append("%s failed" % _n("call", len(failed)))
        tone = "warn"
    if record.get("unbacked"):
        parts.append("the reply claims work no call did")
        tone = "warn"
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
      -> "SYNAPSE made no changes · 2 attempts failed" (tone warn): the case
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
        return ("SYNAPSE made no changes · %d attempt%s failed"
                % (failed, "" if failed == 1 else "s"), "warn")
    return ("SYNAPSE made no changes this turn", "muted")


# ---------------------------------------------------------------------------
# 2 · command rows vs the worker's tools
# ---------------------------------------------------------------------------

# Rows whose outcome depends on one named tool. Only rows whose prompt NAMES
# the tool, or whose outcome no other tool can produce, are listed: a row a
# model can attempt with create/connect/set is not guessed at.
ROW_REQUIRES = {
    "/hda": ("houdini_hda_package",),
}

REASON_REFUSED = ("SYNAPSE can't do this from the panel: this step needs your "
                  "own hand, so use Houdini's UI for it.")
REASON_OFF_ROSTER = ("The current model's last tool list left this out (small "
                     "context window), so it may not manage it. A larger model will.")


def blocks(reason):
    """True when a row's reason means it must send nothing. Only the worker
    policy's refusal is certain on every model; a roster miss is last task's
    list, which can change with the window or the build, so that row dims and
    warns but still sends."""
    return reason == REASON_REFUSED


def row_availability(requires, roster=None, allowed=None):
    """``None`` when every tool in ``requires`` can run, else the reason.

    ``allowed`` is ``worker_policy.is_tool_allowed_for_worker`` (injected so
    this stays pure). ``roster`` is the set of names the current model was
    last given, or ``None`` when unknown (no send yet): unknown never blocks.
    A policy refusal wins over a roster miss, because it holds on every model.
    """
    if not requires:
        return None
    if allowed is None:
        try:
            from synapse.panel.worker_policy import is_tool_allowed_for_worker as allowed
        except ImportError as exc:  # pragma: no cover - policy unavailable: say nothing
            logger.debug("worker policy unavailable, rows not dimmed: %s", exc)
            return None
    for name in requires:
        try:
            ok, _why = allowed(name)
        except (TypeError, ValueError, LookupError, AttributeError) as exc:
            # An unreadable verdict never dims a row: the worker still
            # enforces the policy when the request is sent.
            logger.debug("policy verdict for %s unreadable: %s", name, exc)
            ok = True
        if not ok:
            return REASON_REFUSED
    if roster is not None:
        names = set(roster)
        if any(name not in names for name in requires):
            return REASON_OFF_ROSTER
    return None


_ROSTERS = {}
_ROSTER_LOCK = threading.Lock()


def remember_roster(provider, model, names):
    """Record the tool names the worker advertised to (provider, model).
    Called from the worker thread; read on the Qt thread."""
    if not isinstance(names, (list, tuple, set, frozenset)):
        return
    key = (str(provider or ""), str(model or ""))
    with _ROSTER_LOCK:
        _ROSTERS[key] = frozenset(n for n in names if isinstance(n, str))


def roster_for(provider, model):
    """The last advertised roster for (provider, model), or ``None``."""
    key = (str(provider or ""), str(model or ""))
    with _ROSTER_LOCK:
        return _ROSTERS.get(key)


def forget_rosters():
    """Tests / teardown."""
    with _ROSTER_LOCK:
        _ROSTERS.clear()


# ---------------------------------------------------------------------------
# 3 · the working line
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
    "synapse_solaris_build_graph": "building a network",
    "synapse_light_by_role": "lighting",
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


def step_line(round_no=None, rounds=None, tool=None, count=None, path=None, waiting=False):
    """'Round 2 of 6 · setting parameters (10) · /stage/key_light'.

    Every part is optional and only a real value is shown: no round when the
    worker did not report one, no count below 2, no path the summary lacked.
    ``waiting`` (the model is thinking, no tool in flight) reads
    'waiting for the model'. Returns '' when there is nothing true to say.
    """
    parts = []
    r, total = _count(round_no), _count(rounds)
    if r and total:
        parts.append("Round %d of %d" % (r, total))
    elif r:
        parts.append("Round %d" % r)
    if waiting:
        parts.append("waiting for the model")
    else:
        words = tool_words(tool)
        if words:
            n = _count(count)
            parts.append("%s (%d)" % (words, n) if n and n > 1 else words)
        if isinstance(path, str) and path.startswith("/"):
            parts.append(path)
    text = " · ".join(parts)
    return text[:1].upper() + text[1:]


# ---------------------------------------------------------------------------
# 4 · the context line
# ---------------------------------------------------------------------------

# Below SHOW_AT the line stays empty: on a large window "3% of 200k" is noise.
SHOW_AT = 0.5
SUGGEST_NEW_AT = 0.75


def _k(n):
    return "%dk" % round(n / 1000.0) if n >= 1000 else str(n)


def context_fill(snap):
    """(last_prompt, window, fraction) from a usage_sink snapshot, or None."""
    if not isinstance(snap, dict):
        return None
    used, window = _count(snap.get("last_prompt")), _count(snap.get("context_window"))
    if not used or not window:
        return None
    return used, window, used / float(window)


def context_line(snap):
    """'Context 61% of 16k', or past SUGGEST_NEW_AT
    'Context 82% of 16k · start a new conversation'; '' when unmeasured or
    below SHOW_AT."""
    fill = context_fill(snap)
    if fill is None:
        return ""
    _used, window, frac = fill
    if frac < SHOW_AT:
        return ""
    text = "Context %d%% of %s" % (min(int(round(frac * 100)), 999), _k(window))
    if frac >= SUGGEST_NEW_AT:
        text += " · start a new conversation"
    return text


# ---------------------------------------------------------------------------
# 5 · the change receipt, as rows
# ---------------------------------------------------------------------------

_VERBS = (
    ("delete", "deleted"),
    ("unlock", "unlocked"),
    ("create", "created"),
    ("build", "built"),
    ("connect", "wired"),
    ("link", "linked"),
    ("set", "edited"),
    ("light", "lit"),
    ("layout", "laid out"),
)


def change_verb(tool):
    low = (tool or "").lower()
    for key, verb in _VERBS:
        if key in low:
            return verb
    return "changed"


_NAME = re.compile(r'"name"\s*:\s*"([A-Za-z0-9_.\-]{1,80})"')


def change_path(tool, detail):
    """(node path, verb) for one scene-changing call, or (None, verb).

    A create names its PARENT in the summary; the new node's path is the
    parent plus the requested name. With no name the node's own path is
    unknown, so the row names the parent and says 'created inside'."""
    verb = change_verb(tool)
    path = detail_path(detail)
    if not path:
        return None, verb
    if verb == "created" and isinstance(detail, str) and '"parent"' in detail:
        m = _NAME.search(detail)
        if m:
            return path.rstrip("/") + "/" + m.group(1), verb
        return path, "created inside"
    return path, verb


def receipt_rows(credit):
    """The turn receipt as rows: ``[(path, "created, edited"), ...]``.

    ``credit`` is the panel's ``_turn_evidence()[0]``: one
    ``("DECISION", tool, detail)`` per successful scene-changing call. A row
    needs a node path the call's summary actually named; calls whose summary
    carries none are counted by the badge and listed nowhere (never guessed).
    Paths keep first-seen order; verbs per path keep first-seen order."""
    order, verbs = [], {}
    for entry in credit or ():
        try:
            _kind, tool, detail = entry
        except (TypeError, ValueError):
            continue
        path, verb = change_path(tool, detail)
        if not path:
            continue
        if path not in verbs:
            order.append(path)
            verbs[path] = []
        if verb not in verbs[path]:
            verbs[path].append(verb)
    return [(path, ", ".join(verbs[path])) for path in order]
