"""L4: end a turn that has stopped getting anywhere.

12-09 measurement: six of the day's 15 panel prompts ran to the 25-round cap
and took 698 s of the 822 s total. The model re-inspected the same nodes 10 to
16 times, saying earlier results were truncated, and changed nothing.

A turn now ends early, in words, when either holds before the next tool call
runs:

- the turn has tried a write (a call to a tool that is not read-only,
  whether it succeeded or not), and since then ``rounds`` counted rounds
  ran tool calls and none of them changed the scene: a call to a tool that
  is not read-only that succeeded and reported no no-op (``noop_warning``,
  server/stage_noop.py). A write that reports misses still landed in part
  (a build_graph that made most of its nodes), so it is a change too. Its
  integrity hash cannot overrule that: it covers shallow topology and cook
  counts, and a parm write that landed on a node nobody cooks does not move
  it. A turn that has only read is a
  question, however many nodes it reads, and is not judged by this rule. A
  streak of reads only may still make its first write (a build that opens
  by looking around); a streak that has already tried a write may not.

  Reads after a failed write are how the model recovers (5.105.7 seat run,
  request A: two set_parm calls failed on guessed names, a knowledge lookup
  returned the real ones, and the stop came before they could be used). So
  after a round with a failed write, the next ``FORGIVEN_READS`` rounds in a
  row whose calls are all successful reads are not counted. The third read
  round in a row counts again, so a turn that only reads after a failure
  still stops: at most ``rounds`` + 2 x ``rounds`` rounds. Forgiveness, not
  half-weight reads: at half weight a lookup round can still be the round
  that reaches the limit (3.5 to 4), which is the seat defect itself;
- the same tool with the same arguments is asked for again with nothing new
  run in between: no call the turn had not already made since the scene
  last changed. Reading another node is new information and starts the
  count again, so a question that walks a network is never stopped by it,
  while a loop over the same few nodes is. A real change clears the count.
  For a call whose last run was a successful read, the first repeat is not
  run: the model gets a tool result saying the call already answered in
  this request, with that answer, and to ask with a narrower argument
  (``parm=`` for synapse_knowledge_lookup). Asking for it once more ends the
  turn. A round with such a reply is a counted non-progress round. Reads
  whose answer moves without a scene change (``MOVING_READS``: status polls,
  farm, TOPs, renders, memory, selection) are never answered this way, and a
  failed write or a code run of unknown effect drops the remembered answers.
  Any other call (a write, a failed read, a code run, a moving read) is
  refused on its ``repeats``-th ask.

The watch is built per request (claude_worker._run_turns), so nothing counts
across requests: calls made by an earlier request in the same conversation
never count toward a repeat.

The stop says "changed nothing in the scene" only when every call since the
streak began is known to have changed nothing (reads, no-op writes, code runs
whose hashes did not move). With a failed write or a code run of unknown
effect in it, it says the rounds "did not get closer to the request". Nodes
this request left behind are named: ones a successful call reports it
created, and ones a failed build_graph reports were NOT rolled back
(handlers_solaris_graph._badge_failure_error). A failed build that left nodes
is not progress, but it did change the scene, so it clears the repeat count.

``houdini_execute_python`` and ``houdini_execute_vex`` run any code: a read
as often as a write. A success from one is a scene change only when its
result says so, through the integrity block's ``scene_hash_before`` and
``scene_hash_after`` (two hashes that differ). With no hashes it is not
progress. Calling one is still a write try. The hash covers node cook
counts, so code that only reads but cooks a node can look like a change.

A gateway call (panel/tool_gateway.py) is judged as the tool it runs:
``synapse_call_tool`` with ``{"name": "synapse_inspect_node", "args": {...}}``
is a read of that node, with the same repeat key as the direct call. A
gateway call that names no tool, and ``synapse_find_tool``, run nothing in
the scene: they are reads.

Why the repeat rule is not also held back until a write: the 12-09 runaways
re-read the same nodes 10 to 16 times, and nothing shows they had tried a
write. A pure-read loop would then run to the 25-round cap again.

Only a round that ends in another tool call is judged: a turn that reads and
then answers in text is never stopped by this. A response with no tool calls
does not count as a round. ``SYNAPSE_NO_PROGRESS_ROUNDS`` and
``SYNAPSE_REPEAT_CALLS`` change the limits; 0 switches one off (the repeat
reply goes with the repeat rule).

No Qt, no hou.
"""
from __future__ import annotations

import json
import logging
import os
import re

from synapse.panel.history_view import STOP_PREFIX

logger = logging.getLogger(__name__)

ROUNDS = 4
REPEATS = 4
#: Read rounds in a row after a failed write that are not counted.
FORGIVEN_READS = 2
#: How much of the earlier answer the repeat reply carries.
ANSWER_CHARS = 3000

#: Tools that are not on the bridge's read-only list (bridge_adapter.
#: _READ_ONLY_TOOLS decides what skips the bridge, not what changes the scene)
#: but do not change the scene: notes and decisions, a parked proposal, reads
#: of renders and processes. A success from one of them is not progress.
NOT_SCENE_CHANGES = frozenset({
    "synapse_decide", "synapse_add_memory", "synapse_memory_write",
    "synapse_project_setup", "synapse_group_memory", "synapse_propose_graph",
    "synapse_render_processes", "synapse_validate_frame", "cops_temporal_analysis",
    "synapse_find_tool", "synapse_call_tool",
    # A sim cache job writes frames out of process, off the node graph; a
    # status poll or an estimate is not progress on the artist's request.
    "synapse_sim_cache",
})
#: Tools that run any code. A success is a scene change only when the result
#: reports one (``scene_changed``).
UNKNOWN_EFFECT = frozenset({"houdini_execute_python", "houdini_execute_vex"})
#: Of NOT_SCENE_CHANGES, the ones that only read: calling one is not trying a write.
READS_OFF_THE_LIST = frozenset({
    "synapse_render_processes", "synapse_validate_frame", "cops_temporal_analysis",
    "synapse_find_tool", "synapse_call_tool",
})
#: Reads whose answer can move with no scene change (status polls, renders,
#: farm, TOPs, memory, the artist's selection): never answered from an
#: earlier run. They are still reads for the forgiveness, and a repeat of one
#: keeps the plain ``repeats`` limit.
MOVING_READS = frozenset({
    "synapse_render_farm_status", "synapse_render_processes", "synapse_health",
    "synapse_ping", "synapse_metrics", "synapse_live_metrics", "synapse_router_stats",
    "synapse_memory_status", "synapse_memory_query", "synapse_recall", "synapse_context",
    "synapse_validate_frame", "cops_analyze_render", "cops_read_layer_info",
    "cops_temporal_analysis", "houdini_capture_viewport", "houdini_get_selection",
    "synapse_inspect_selection",
    "synapse_sim_cache",            # status: the job moves on its own
})
#: Round 3 (12-12): rounds in a row in which every tool call arrived cut (its
#: reply hit the length limit, or its arguments were not JSON) that end the
#: turn. Cut calls never run and never reach this watch (claude_worker), so
#: they are stopped by their own count.
CUT_ROUNDS = 2

#: A narrower argument to suggest in the repeat reply, per tool.
NARROWER = {
    "synapse_knowledge_lookup": "pass parm=<the artist's words for the parameter>",
}

#: Result keys that name a node the tool made, for tools request_scope's
#: reading does not list. Each call to these makes new nodes
#: (server/handlers_material.py), never reuses one.
_CREATED_KEYS = {
    "houdini_assign_material": ("node_path",),
    "houdini_create_textured_material": ("matlib_path", "assign_node"),
}

#: Node paths in a failed build's badge report: "...after cooking: /stage/a: msg; /stage/b: msg".
_LEFT_PATH = re.compile(r"(?:cooking: |; )(/[^\s:;,\"]+): ")


def _limit(name, default):
    raw = os.environ.get(name, "")
    try:
        value = int(raw) if str(raw).strip() else default
    except ValueError:
        value = default
    return value if value > 0 else None


def call_key(name, tool_input):
    """The same key the retry breaker uses: name plus canonical arguments."""
    return (name, json.dumps(tool_input, sort_keys=True, default=str))


def effective_call(block):
    """``(name, input)`` of the tool ``block`` runs: for a gateway
    ``synapse_call_tool``, the inner tool and its arguments, read the way the
    gateway reads them (tool_gateway._prepare); for any other block, its own."""
    name = block.get("name")
    tool_input = block.get("input") or {}
    if name == "synapse_call_tool" and isinstance(tool_input, dict):
        inner = tool_input.get("name")
        if isinstance(inner, str) and inner.strip():
            try:
                from synapse.panel.tool_gateway import _parse_args
                args = _parse_args(tool_input.get("args"))
            except Exception as exc:  # noqa: BLE001 -- judge the gateway block itself
                logger.debug("gateway args not read: %s", exc)
                return name, tool_input
            if args is not None:
                return inner.strip(), args
    return name, tool_input


def _integrity_block(result):
    """The ``_integrity`` block of a tool result, at the top or in a JSON text
    item of its ``content`` (as claude_worker._track_integrity reads it)."""
    if not isinstance(result, dict):
        return None
    block = result.get("_integrity")
    if block is None and isinstance(result.get("content"), list):
        for item in result["content"]:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                try:
                    parsed = json.loads(item["text"])
                except (ValueError, TypeError):
                    continue
                if isinstance(parsed, dict) and "_integrity" in parsed:
                    block = parsed["_integrity"]
                    break
    return block if isinstance(block, dict) else None


def scene_changed(result):
    """True when a tool result's integrity block shows the scene hash moved,
    False when it shows it did not, None when it shows neither (no block, or
    a hash was not taken)."""
    block = _integrity_block(result)
    if block is None:
        return None
    before, after = block.get("scene_hash_before"), block.get("scene_hash_after")
    if not (isinstance(before, str) and before and isinstance(after, str) and after):
        return None
    return before != after


def result_text(content):
    """The text of a tool_result ``content``: a string, or its text items joined."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(item.get("text") for item in content
                         if isinstance(item, dict) and isinstance(item.get("text"), str))
    return ""


def left_by_failed_build(text):
    """Node paths a failed build says it left in the network (not rolled back)."""
    if "NOT rolled back" not in text:
        return []
    return list(dict.fromkeys(_LEFT_PATH.findall(text)))


def _created_by(name, text):
    """Node paths a successful result says it created: request_scope's reading,
    plus ``_CREATED_KEYS``. A dry run names nodes it did not make."""
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return []
    if not isinstance(payload, dict) or payload.get("dry_run"):
        return []
    if name in _CREATED_KEYS:
        return [payload[key] for key in _CREATED_KEYS[name]
                if isinstance(payload.get(key), str) and payload[key].startswith("/")]
    try:
        from synapse.core.request_scope import created_paths_from_result
    except ImportError:
        return []
    return created_paths_from_result(name, payload)


def _deleted_by(tool_input, text):
    """The path a successful houdini_delete_node removed: the result's, else
    the call's (``node`` or one of its aliases)."""
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        payload = None
    named = [payload.get("deleted")] if isinstance(payload, dict) else []
    if isinstance(tool_input, dict):
        named += [tool_input.get(key) for key in ("node", "path", "node_path")]
    return next((p.rstrip("/") for p in named if isinstance(p, str) and p.rstrip("/")), None)


def _clip(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _moving(name):
    if name in MOVING_READS or name.startswith("tops_"):
        return True
    try:
        from synapse.core.farm_contract import FARM_READ_TOOLS
    except ImportError:
        return name.startswith("synapse_farm_")
    return name in FARM_READ_TOOLS


def _policy_reads():
    try:
        from synapse.panel.worker_policy import is_read_only_tool
    except ImportError:
        return None
    return is_read_only_tool


class ProgressWatch:
    """Per-turn bookkeeping for the no-progress stop."""

    def __init__(self, is_read_only=None, is_read=None):
        self.rounds_limit = _limit("SYNAPSE_NO_PROGRESS_ROUNDS", ROUNDS)
        self.repeat_limit = _limit("SYNAPSE_REPEAT_CALLS", REPEATS)
        if is_read_only is None:
            try:
                from synapse.panel.bridge_adapter import is_read_only
            except Exception as exc:  # noqa: BLE001 -- no classification: the rounds rule is off
                logger.debug("read-only classification unavailable: %s", exc)
                is_read_only = None
        self._is_read_only = is_read_only
        # What counts as a read for the forgiveness and the repeat reply: the
        # worker policy's flag (the tool definition), else the bridge list.
        self._is_read_tool = is_read or _policy_reads() or is_read_only
        self.idle_rounds = 0           # counted rounds, since the first write try, with no change
        self.streak = 0                # all rounds since the first write try / last change
        self.counts = {}               # call key -> times asked since the last new call
        self.seen = set()              # call keys run since the last scene change
        self.answers = {}              # call key -> text of its last successful read
        self.nudged = set()            # call keys answered with the repeat reply
        self.nudges = {}               # index in the round's calls -> reply text (set by check)
        self.armed = False             # the turn has tried a write
        self.tried = []                # [(name, args text, outcome)] in order, one per key
        self.left = {}                 # node path -> how it was left
        self._tried_index = {}
        self._forgive = 0              # read rounds still not counted
        self._uncertain = False        # a call in the streak may have changed the scene
        self._changed = False
        self._wrote_while_idle = False   # a scene-changing tool ran in this idle streak
        self._new_round()

    def _new_round(self):
        self._changed = False
        self._moved = False            # a failed call left nodes
        self._all_reads = True         # every call so far a successful read
        self._failed_write = False
        self._nudged_round = False

    def _changes_scene(self, name):
        if name in NOT_SCENE_CHANGES or self._is_read_only is None:
            return False
        return not self._is_read_only(name)

    def _writes(self, calls):
        return any(self._changes_scene(effective_call(block)[0]) for block in calls)

    def _tries_write(self, name):
        """A call that may change something: not on the read-only list, and
        not one of the reads off it."""
        if self._is_read_only is None or name in READS_OFF_THE_LIST:
            return False
        return not self._is_read_only(name)

    def _is_read(self, name):
        if name in UNKNOWN_EFFECT:
            return False
        if name in READS_OFF_THE_LIST:
            return True
        return bool(self._is_read_tool is not None and self._is_read_tool(name))

    @staticmethod
    def _count(counts, seen, nudged, key):
        """Count one ask of ``key``: a call not run since the last change is
        new information and starts every count again."""
        if key not in seen:
            seen.add(key)
            counts.clear()
            nudged.clear()
        counts[key] = counts.get(key, 0) + 1
        return counts[key]

    def _forget_reads(self):
        self.counts.clear()
        self.seen.clear()
        self.answers.clear()
        self.nudged.clear()

    def _note(self, key, name, outcome):
        entry = (name, _clip(key[1], 100), outcome)
        if key in self._tried_index:
            self.tried[self._tried_index[key]] = entry
        else:
            self._tried_index[key] = len(self.tried)
            self.tried.append(entry)

    # -- before a round runs --------------------------------------------------

    def check(self, calls):
        """Why the turn should stop before running ``calls``, or None. Also
        sets ``nudges``: the calls to answer with the repeat reply."""
        self.nudges = {}
        if not calls:
            return None
        if (self.rounds_limit is not None and self._is_read_only is not None
                and self.idle_rounds >= self.rounds_limit
                and not (self._writes(calls) and not self._wrote_while_idle)):
            # A build that opened with reads gets its first write; a streak
            # that already tried writes and changed nothing does not.
            return {"reason": "rounds", "rounds": self.streak}
        if self.repeat_limit is not None:
            pending, seen, nudged = dict(self.counts), set(self.seen), set(self.nudged)
            nudges = {}
            for index, block in enumerate(calls):
                name, tool_input = effective_call(block)
                key = call_key(name, tool_input)
                was_nudged = key in nudged
                times = self._count(pending, seen, nudged, key)
                if times >= self.repeat_limit or was_nudged:
                    stop = {"reason": "repeat", "call": name, "times": times, "input": key[1]}
                    if was_nudged:
                        stop["nudged"] = True
                    return stop
                if times >= 2 and key in self.answers:
                    nudged.add(key)
                    nudges[index] = self._reply(name, key)
            self.nudges = nudges
        return None

    def _reply(self, name, key):
        hint = NARROWER.get(name)
        lines = ["Not run again: %s with these same arguments already ran in this request "
                 "and returned the answer below, and no call since has changed the scene. "
                 "Use that answer, or call again with a narrower argument%s. Asking for "
                 "this exact call once more ends the request."
                 % (name, " (%s)" % hint if hint else ""),
                 "", "Earlier answer:", self.answers[key][:ANSWER_CHARS]]
        if len(self.answers[key]) > ANSWER_CHARS:
            lines.append("(earlier answer shortened here)")
        return "\n".join(lines)

    # -- as calls finish ------------------------------------------------------

    def record_nudge(self, block):
        """Note one call answered with the repeat reply instead of running."""
        name, tool_input = effective_call(block)
        key = call_key(name, tool_input)
        self._count(self.counts, self.seen, self.nudged, key)
        self.nudged.add(key)
        self._nudged_round = True
        self._all_reads = False
        self._note(key, name, "not run again: it had already answered")

    def record(self, block, is_error, misses, noop, changed=None, result=None):
        """Note one call that ran. ``changed`` is ``scene_changed`` of its
        result (None when not known); ``result`` the tool_result content."""
        name, tool_input = effective_call(block)
        key = call_key(name, tool_input)
        self._count(self.counts, self.seen, self.nudged, key)
        text = result_text(result)
        tries_write = self._tries_write(name)
        if tries_write:
            self.armed = True
        unknown = name in UNKNOWN_EFFECT
        read_only = not unknown and not self._changes_scene(name)
        if not read_only:
            self._wrote_while_idle = True
        if is_error is False and self._is_read(name):
            if not _moving(name):
                self.answers[key] = text
        else:
            self._all_reads = False
            self.answers.pop(key, None)
        if (is_error and tries_write) or (unknown and changed is not False):
            # It may have changed the scene: earlier reads are not answers now.
            self.answers.clear()
            self._uncertain = True
            self._failed_write = self._failed_write or bool(is_error and tries_write)
        if is_error:
            outcome = "failed"
            for path in left_by_failed_build(text):
                self.left[path] = "was left in the scene by a build that failed and was not rolled back"
                self._moved = True
        elif noop or misses:
            outcome = "ran, but changed nothing it was meant to" if noop else "ran with misses"
        elif unknown:
            outcome = "changed the scene" if changed else "ran; no scene change reported"
        else:
            outcome = "ok" if read_only else "changed the scene"
        if is_error is False and not noop and not read_only:
            if unknown:
                self._changed = self._changed or changed is True
            else:
                # Misses or not, it landed (in part): a change.
                self._changed = True
        if is_error is False and not read_only:
            # A node that was made is there even when it changed nothing (noop).
            for path in _created_by(name, text):
                self.left.setdefault(path, "was made in this request")
            if name == "houdini_delete_node":
                gone = _deleted_by(tool_input, text)
                if gone:
                    self.left = {path: how for path, how in self.left.items()
                                 if path != gone and not path.startswith(gone + "/")}
        self._note(key, name, outcome)

    def end_round(self, ran_calls):
        """Close a round that ran ``ran_calls`` calls."""
        if not ran_calls:
            return
        if self._changed:
            self.idle_rounds = 0
            self.streak = 0
            self._forget_reads()
            self._wrote_while_idle = False
            self._forgive = 0
            self._uncertain = False
        else:
            if self._moved:
                # Not progress, but the scene is not what earlier reads saw.
                self._forget_reads()
            if self.armed:
                self.streak += 1
                if self._all_reads and self._forgive > 0:
                    self._forgive -= 1
                else:
                    self.idle_rounds += 1
                if self._failed_write:
                    self._forgive = FORGIVEN_READS
                elif not self._all_reads:
                    self._forgive = 0
        self._new_round()

    # -- the reply ---------------------------------------------------------------

    def left_nodes(self):
        """The nodes this request left in the scene, top-most only: one inside
        another listed node is not named."""
        return [path for path in self.left
                if not any(path.startswith(other + "/") for other in self.left)]

    def closing_text(self, stop):
        if stop.get("reason") == "repeat":
            if stop.get("nudged"):
                why = ("I was about to run %s with the same arguments for the %s time. It "
                       "had already answered in this request, and I had been shown that "
                       "answer again" % (stop.get("call"), _ordinal(stop.get("times"))))
            else:
                why = ("I was about to run %s with the same arguments for the %s time, with "
                       "nothing new learned in between"
                       % (stop.get("call"), _ordinal(stop.get("times"))))
        elif self._uncertain or self.left:
            why = ("the last %d rounds of tool calls did not get closer to the request"
                   % stop.get("rounds", 0))
        else:
            why = ("the last %d rounds of tool calls changed nothing in the scene"
                   % stop.get("rounds", 0))
        lines = [STOP_PREFIX + "%s, so I was not getting "
                 "anywhere. That next step did not run, and nothing changed after the "
                 "last tool result." % why]
        if self.left:
            lines.append("")
            left = self.left_nodes()
            for path in left[:8]:
                lines.append("%s %s." % (path, self.left[path]))
            if len(left) > 8:
                lines.append("(%d more nodes not listed)" % (len(left) - 8))
        if self.tried:
            lines.append("")
            lines.append("What I tried:")
            shown = self.tried[-8:]
            if len(self.tried) > len(shown):
                lines.append("- (%d earlier calls not listed)" % (len(self.tried) - len(shown)))
            for name, args, outcome in shown:
                lines.append("- %s %s: %s" % (name, args, outcome))
        lines.append("")
        lines.append("Tell me what to change or check first, and send the request again.")
        return "\n".join(lines)


def cut_closing_text(rounds, reasons):
    """The closing line for a turn ended by ``CUT_ROUNDS`` all-cut rounds.
    ``reasons`` are the cut reasons of those rounds' calls."""
    if all(reason in ("length", "length_after") for reason in reasons):
        why = "my replies kept hitting their length limit"
    else:
        why = ("my replies kept arriving cut off (at their length limit, or with "
               "arguments that were not valid JSON)")
    return (STOP_PREFIX + "%s, %d rounds in a row, so no tool call was finished. Nothing "
            "was built or changed in Houdini.\n\nYou can ask again with a smaller "
            "request." % (why, rounds))


def _ordinal(n):
    return {2: "second", 3: "third", 4: "fourth", 5: "fifth"}.get(n, "%sth" % n)
