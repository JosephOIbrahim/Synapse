"""capability_view - what the panel SAYS, matched to what SYNAPSE can DO.

Five display rules, one module, no Qt and no ``hou`` (every rule tests
headless; the panel supplies the labels and menus):

1. ``scene_stamp`` - the one line under a finished reply that says where the
   reply came from. It reads the worker's ``scene_check`` record (the 5.105.7
   fact-sheet rewrite contract: ``state`` rewritten | shown_as_written |
   not_checked, ``why``, ``nodes_read``) and the turn receipt's change count.
   It never says "verified" or "checked": the rewrite halves false claims, it
   does not end them, so the stamp names the SOURCE of the words, not a
   guarantee. A skipped check is shown, never silent.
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

import re
import threading

# ---------------------------------------------------------------------------
# 1 · scene stamp
# ---------------------------------------------------------------------------

STAMP_STATES = ("rewritten", "shown_as_written", "not_checked")

# The contract's ``why`` codes, in the artist's words. An unknown code falls
# back to a plain sentence rather than leaking the code.
_WHY_WORDS = {
    "last_round": "the round limit was reached",
    "unread": "the scene could not be read",
    "no_window": "the model's window was too small",
    "tool_use": "the model asked for another tool",
    "cut_off": "the rewrite was cut off",
    "empty": "the rewrite came back empty",
    "aborted": "the task was stopped",
    "error": "the check failed",
}


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def scene_stamp(scene_check=None, changes=None):
    """The line under a finished reply, as ``(text, tone)``, or ``None``.

    ``scene_check`` is the worker's record (or ``None`` when this build's
    worker publishes none). ``changes`` is the turn receipt's count of
    SYNAPSE undo entries (``None`` when the undo history was unreadable).

    * rewritten -> "Written from the scene · N nodes read" (tone ok)
    * shown_as_written -> "Shown as written · <why>" (tone warn)
    * not_checked with changes in the receipt
      -> "Not checked against the scene" (tone warn)
    * no record at all (no checking worker in this build) -> None
    * not_checked and no changes -> None
    """
    record = scene_check if isinstance(scene_check, dict) else {}
    state = record.get("state")
    if state == "rewritten":
        read = _count(record.get("nodes_read"))
        if read:
            return ("Written from the scene · %d node%s read"
                    % (read, "" if read == 1 else "s"), "ok")
        return ("Written from the scene", "ok")
    if state == "shown_as_written":
        why = _WHY_WORDS.get(record.get("why"), "the check did not finish")
        return ("Shown as written · %s" % why, "warn")
    # No record means nothing in this build checks replies: say nothing,
    # rather than "Not checked" under every turn. Only an explicit
    # not_checked from a checking worker, on a turn that changed the scene,
    # earns that line.
    if state == "not_checked" and _count(changes):
        return ("Not checked against the scene", "warn")
    return None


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

REASON_REFUSED = ("SYNAPSE can't do this from the panel. Packaging an asset "
                  "needs your approval, so use Houdini's own UI for this step.")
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
        except Exception:  # pragma: no cover - policy unavailable: say nothing
            return None
    for name in requires:
        try:
            ok, _why = allowed(name)
        except Exception:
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
