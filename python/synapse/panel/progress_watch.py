"""L4: end a turn that has stopped getting anywhere.

12-09 measurement: six of the day's 15 panel prompts ran to the 25-round cap
and took 698 s of the 822 s total. The model re-inspected the same nodes 10 to
16 times, saying earlier results were truncated, and changed nothing.

A turn now ends early, in words, when either holds before the next tool call
runs:

- ``rounds`` rounds in a row ran tool calls and none of them changed the
  scene: a call to a tool that is not read-only that succeeded and reported
  no miss and no no-op (``noop_warning``, server/stage_noop.py). A streak
  of reads only may still make its first write (a build that opens by
  looking around); a streak that has already tried a write may not;
- the same tool with the same arguments is asked for a ``repeats``-th time
  since the scene last changed. A read after a real change is a check of
  that change, so a change clears the count.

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
REPEATS = 3

#: Tools that are not on the bridge's read-only list (bridge_adapter.
#: _READ_ONLY_TOOLS decides what skips the bridge, not what changes the scene)
#: but do not change the scene: notes and decisions, a parked proposal, reads
#: of renders and processes. A success from one of them is not progress.
NOT_SCENE_CHANGES = frozenset({
    "synapse_decide", "synapse_add_memory", "synapse_memory_write",
    "synapse_project_setup", "synapse_group_memory", "synapse_propose_graph",
    "synapse_render_processes", "synapse_validate_frame", "cops_temporal_analysis",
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
        self.idle_rounds = 0           # rounds in a row with calls and no scene change
        self.counts = {}               # call key -> times run since the last scene change
        self.tried = []                # [(name, args text, outcome)] in order, one per key
        self._tried_index = {}
        self._changed = False
        self._wrote_while_idle = False   # a scene-changing tool ran in this idle streak

    def _changes_scene(self, name):
        if name in NOT_SCENE_CHANGES or self._is_read_only is None:
            return False
        return not self._is_read_only(name)

    def _writes(self, calls):
        return any(self._changes_scene(block.get("name")) for block in calls)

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
            pending = dict(self.counts)
            for block in calls:
                key = call_key(block.get("name"), block.get("input") or {})
                pending[key] = pending.get(key, 0) + 1
                if pending[key] >= self.repeat_limit:
                    return {"reason": "repeat", "call": block.get("name"),
                            "times": pending[key], "input": key[1]}
        return None

    # -- as calls finish ------------------------------------------------------

    def record(self, block, is_error, misses, noop):
        """Note one call that ran."""
        name = block.get("name")
        key = call_key(name, block.get("input") or {})
        self.counts[key] = self.counts.get(key, 0) + 1
        read_only = not self._changes_scene(name)
        if not read_only:
            self._wrote_while_idle = True
        if is_error:
            outcome = "failed"
        elif noop or misses:
            outcome = "ran, but changed nothing it was meant to" if noop else "ran with misses"
        else:
            outcome = "ok" if read_only else "changed the scene"
        if is_error is False and not misses and not noop and not read_only:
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
            self._wrote_while_idle = False
        else:
            self.idle_rounds += 1
        self._changed = False

    # -- the reply ---------------------------------------------------------------

    def closing_text(self, stop):
        if stop.get("reason") == "repeat":
            why = ("I was about to run %s with the same arguments for the %s time since "
                   "anything in the scene last changed" % (stop.get("call"), _ordinal(stop.get("times"))))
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
