"""L4: end a turn that has stopped getting anywhere.

12-09 measurement: six of the day's 15 panel prompts ran to the 25-round cap
and took 698 s of the 822 s total. The model re-inspected the same nodes 10 to
16 times, saying earlier results were truncated, and changed nothing.

A turn now ends early, in words, when either holds before the next tool call
runs:

- the turn has tried a write (a call to a tool that is not read-only,
  whether it succeeded or not), and since then ``rounds`` rounds in a row
  ran tool calls and none of them changed the scene: a call to a tool that
  is not read-only that succeeded and reported no no-op (``noop_warning``,
  server/stage_noop.py). A write that reports misses still landed in part
  (a build_graph that made most of its nodes), so it is a change too. Its
  integrity hash cannot overrule that: it covers shallow topology and cook
  counts, and a parm write that landed on a node nobody cooks does not move
  it. A turn that has only read is a
  question, however many nodes it reads, and is not judged by this rule. A
  streak of reads only may still make its first write (a build that opens
  by looking around); a streak that has already tried a write may not;
- the same tool with the same arguments is asked for a ``repeats``-th time
  with nothing new run in between: no call the turn had not already made
  since the scene last changed. Three identical reads run; the fourth is
  refused. Reading another node is new information and starts the count
  again, so a question that walks a network is never stopped by it, while
  a loop over the same few nodes is. A real change clears the count.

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
``SYNAPSE_REPEAT_CALLS`` change the limits; 0 switches one off.

No Qt, no hou.
"""
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger(__name__)

ROUNDS = 4
REPEATS = 4

#: Tools that are not on the bridge's read-only list (bridge_adapter.
#: _READ_ONLY_TOOLS decides what skips the bridge, not what changes the scene)
#: but do not change the scene: notes and decisions, a parked proposal, reads
#: of renders and processes. A success from one of them is not progress.
NOT_SCENE_CHANGES = frozenset({
    "synapse_decide", "synapse_add_memory", "synapse_memory_write",
    "synapse_project_setup", "synapse_group_memory", "synapse_propose_graph",
    "synapse_render_processes", "synapse_validate_frame", "cops_temporal_analysis",
    "synapse_find_tool", "synapse_call_tool",
})
#: Tools that run any code. A success is a scene change only when the result
#: reports one (``scene_changed``).
UNKNOWN_EFFECT = frozenset({"houdini_execute_python", "houdini_execute_vex"})
#: Of NOT_SCENE_CHANGES, the ones that only read: calling one is not trying a write.
READS_OFF_THE_LIST = frozenset({
    "synapse_render_processes", "synapse_validate_frame", "cops_temporal_analysis",
    "synapse_find_tool", "synapse_call_tool",
})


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


def _clip(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


class ProgressWatch:
    """Per-turn bookkeeping for the no-progress stop."""

    def __init__(self, is_read_only=None):
        self.rounds_limit = _limit("SYNAPSE_NO_PROGRESS_ROUNDS", ROUNDS)
        self.repeat_limit = _limit("SYNAPSE_REPEAT_CALLS", REPEATS)
        if is_read_only is None:
            try:
                from synapse.panel.bridge_adapter import is_read_only
            except Exception as exc:  # noqa: BLE001 -- no classification: the rounds rule is off
                logger.debug("read-only classification unavailable: %s", exc)
                is_read_only = None
        self._is_read_only = is_read_only
        self.idle_rounds = 0           # rounds in a row, since the first write try, with no change
        self.counts = {}               # call key -> times run since the last new call
        self.seen = set()              # call keys run since the last scene change
        self.armed = False             # the turn has tried a write
        self.tried = []                # [(name, args text, outcome)] in order, one per key
        self._tried_index = {}
        self._changed = False
        self._wrote_while_idle = False   # a scene-changing tool ran in this idle streak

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

    def _count(self, counts, seen, key):
        """Count one run of ``key``: a call not run since the last change is
        new information and starts every count again."""
        if key not in seen:
            seen.add(key)
            counts.clear()
        counts[key] = counts.get(key, 0) + 1
        return counts[key]

    # -- before a round runs --------------------------------------------------

    def check(self, calls):
        """Why the turn should stop before running ``calls``, or None."""
        if not calls:
            return None
        if (self.rounds_limit is not None and self._is_read_only is not None
                and self.idle_rounds >= self.rounds_limit
                and not (self._writes(calls) and not self._wrote_while_idle)):
            # A build that opened with reads gets its first write; a streak
            # that already tried writes and changed nothing does not.
            return {"reason": "rounds", "rounds": self.idle_rounds}
        if self.repeat_limit is not None:
            pending, seen = dict(self.counts), set(self.seen)
            for block in calls:
                name, tool_input = effective_call(block)
                key = call_key(name, tool_input)
                times = self._count(pending, seen, key)
                if times >= self.repeat_limit:
                    return {"reason": "repeat", "call": name,
                            "times": times, "input": key[1]}
        return None

    # -- as calls finish ------------------------------------------------------

    def record(self, block, is_error, misses, noop, changed=None):
        """Note one call that ran. ``changed`` is ``scene_changed`` of its
        result (None when not known)."""
        name, tool_input = effective_call(block)
        key = call_key(name, tool_input)
        self._count(self.counts, self.seen, key)
        if self._tries_write(name):
            self.armed = True
        unknown = name in UNKNOWN_EFFECT
        read_only = not unknown and not self._changes_scene(name)
        if not read_only:
            self._wrote_while_idle = True
        if is_error:
            outcome = "failed"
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
        entry = (name, _clip(key[1], 100), outcome)
        if key in self._tried_index:
            self.tried[self._tried_index[key]] = entry
        else:
            self._tried_index[key] = len(self.tried)
            self.tried.append(entry)

    def end_round(self, ran_calls):
        """Close a round that ran ``ran_calls`` calls."""
        if not ran_calls:
            return
        if self._changed:
            self.idle_rounds = 0
            self.counts.clear()
            self.seen.clear()
            self._wrote_while_idle = False
        elif self.armed:
            self.idle_rounds += 1
        self._changed = False

    # -- the reply ---------------------------------------------------------------

    def closing_text(self, stop):
        if stop.get("reason") == "repeat":
            why = ("I was about to run %s with the same arguments for the %s time, with "
                   "nothing new learned in between" % (stop.get("call"), _ordinal(stop.get("times"))))
        else:
            why = ("the last %d rounds of tool calls changed nothing in the scene"
                   % stop.get("rounds", 0))
        lines = ["I stopped without finishing this request: %s, so I was not getting "
                 "anywhere. That next step did not run, and nothing changed after the "
                 "last tool result." % why]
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


def _ordinal(n):
    return {2: "second", 3: "third", 4: "fourth", 5: "fifth"}.get(n, "%sth" % n)
