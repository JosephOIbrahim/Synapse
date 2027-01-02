"""
Claude API Streaming Worker -- QThread with full tool-use conversation loop.

Runs on a background QThread. Streams text tokens to the panel via signals.
When Claude requests tool calls, emits ToolRequest objects for main-thread
execution via ToolExecutor, then feeds results back into the conversation.

No hou.* imports. No Houdini dependency. Per-engine transport is delegated
to a StreamProvider (providers/) — the conversation loop is engine-neutral.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time

try:
    from PySide6.QtCore import QThread, Signal
except ImportError:
    from PySide2.QtCore import QThread, Signal

from .providers.registry import (
    ANTHROPIC_MODEL as _MODEL,
    ANTHROPIC_MAX_TOKENS as _MAX_TOKENS,
    build_provider as _build_provider,
)
from .activity import with_undo_receipt
from .error_translator import translate_tool_error
from .retry_breaker import ABANDON_THRESHOLD, breaker_message
from .tool_bridge import get_anthropic_tools_for_worker
from .tool_executor import ToolRequest, try_mcp_tool_call
from .worker_policy import denial_tool_result, is_tool_allowed_for_worker
from synapse.core.tool_results import failure_detail, result_misses, unpack_tool_result
from synapse.panel.progress_watch import scene_changed as _scene_changed


#: Key the worker puts FIRST in a miss-carrying tool_result (TT-1).
MISSES_NOTE_KEY = "synapse_reported_misses"


def _counts_as_abandon(exc, tool_name):
    """True when a failed call may still be running and the tool changes the scene.

    BRAINSTEM-5: the panel's MCP client keeps the server-attached outcome on the
    exception (``tool_executor._MCPLocalClient.call_tool``). An
    ``unknown_outcome`` on a MUTATING tool is an abandon the F2 retry breaker
    must count, exactly like the legacy text variant it used to rely on. A read
    changes nothing, so it never counts. If the read-only classification cannot
    be loaded, count it: the breaker only throttles re-issues, and undercounting
    an unknown outcome is the failure mode that re-issues a running change.
    """
    outcome = getattr(exc, "outcome", None)
    if not isinstance(outcome, dict) or outcome.get("outcome") != "unknown_outcome":
        return False
    return _may_mutate(tool_name)


def _may_mutate(tool_name):
    """Until we can identify a read, a lost reply may hide a scene change."""
    try:
        from .bridge_adapter import is_read_only
        return not is_read_only(tool_name)
    except Exception:  # noqa: BLE001 -- unloadable classification counts, never crashes
        logger.debug(
            "read-only classification unavailable for %s; counting the "
            "unknown outcome as an abandon", tool_name, exc_info=True)
        return True


#: Sending one of these a second time with the same input lands the same state.
#: Anything else may add a second node, wire, layer or render.
_REPEAT_SAFE = frozenset({
    "houdini_set_parm", "houdini_set_keyframe", "houdini_render_settings",
    "houdini_connect_nodes", "houdini_delete_node", "houdini_layout_network",
    "synapse_spatial_trail", "synapse_emergency_halt", "synapse_render_stop",
    "tops_cancel_cook", "tops_pause_cook", "tops_dirty_node",
    "synapse_validate_frame", "synapse_render_processes", "synapse_propose_graph",
})

_NOT_SENT_AGAIN = (
    "Not sent again: this same call may already have run, in part or whole, so sending "
    "it twice could make everything twice. Read the network to see what is there, tell "
    "the artist, and do not send this call again in this request.")


def _result_content(payload, misses):
    """The tool_result text for a landed call.

    With misses, the payload leads with one key naming them, so the model
    cannot skim past a miss buried inside a success payload (TT-1). It stays
    one JSON object: history readers (recall_card) parse this text back.
    """
    if misses and isinstance(payload, dict):
        noted = {MISSES_NOTE_KEY: {
            "note": "This call ran but reported misses. Name each one to the artist.",
            "misses": list(misses)}}
        noted.update(payload)
        payload = noted
    return json.dumps(payload, default=str)


# W5-PANEL item 3: fold each API call's real token usage into the per-task sink
# so the Token tab (face_token) can read a receipt instead of a dead counter.
# Import-guarded — a sink that fails to load must never break a turn.
try:
    from .usage_sink import USAGE_SINK
except Exception:  # pragma: no cover
    USAGE_SINK = None

logger = logging.getLogger(__name__)

_MAX_TOOL_ITERATIONS = 25

# BP9-WORKER: per-turn usage ledger. One JSON row per conversation loop,
# appended on the worker thread from the loop's ``finally`` so every exit
# (abort return, end_turn, cap-hit fallthrough, raise) leaves a row. Disk
# trouble is swallowed there -- a ledger can never become stream_error.
_USAGE_LEDGER_NAME = "turns.jsonl"


def _usage_ledger_path() -> str:
    """``~/.synapse/usage/turns.jsonl`` (override: ``SYNAPSE_USAGE_LEDGER``)."""
    override = os.environ.get("SYNAPSE_USAGE_LEDGER")
    if override:
        return override
    return os.path.join(os.path.expanduser("~"), ".synapse", "usage", _USAGE_LEDGER_NAME)
_TOOL_WAIT_TIMEOUT = 30.0   # floor; C7 raises per-tool via _wait_budget()


def _wait_budget(tool_name):
    """Qt-fallback wait budget for a tool (C7): at least _TOOL_WAIT_TIMEOUT,
    raised to the shared per-tool table (+5s margin) for slow tools — a render
    (120s) or sequence (600s) must not be reported dead at 30s."""
    try:
        from synapse.core.timeouts import timeout_for
        return max(_TOOL_WAIT_TIMEOUT, timeout_for(tool_name) + 5.0)
    except Exception:
        return _TOOL_WAIT_TIMEOUT


def _spawn_off_main_tool_thread(executor, request: ToolRequest) -> None:
    """Run ``executor.execute_tool_off_main(request)`` on a short-lived daemon
    thread so the handler's internal ``run_on_main`` calls take the DEFERRED
    path instead of Fast path 2 inline. Lives at module scope so it is testable
    without constructing a full ClaudeWorker."""
    t = threading.Thread(
        target=executor.execute_tool_off_main,
        args=(request,),
        name="synapse.panel.tool.{}".format(request.tool_name),
        daemon=True,
    )
    t.start()


_SHORT_ROSTER_NOTE = (
    "\n\nOnly the tools in this session's tool list exist. Where an instruction "
    "above names another tool, use the nearest listed one, or say it is not "
    "available with this model.")


#: Times one request is fitted again after the service refuses it for size.
_OVERFLOW_REFITS = 3
#: How a provider marks a window that is a default, reported while the model
#: is not loaded (providers/ollama_provider.py).
_NOT_LOADED_SOURCE = "not loaded yet"


def _window_too_small(window, source, system, tools):
    """A sentence for the artist when a REPORTED window is smaller than the
    shortest request SYNAPSE can send, else None. An assumed window (a model
    not loaded yet) is not reported, so it never produces the sentence."""
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        return None
    src = source() if callable(source) else source
    if not isinstance(src, str) or "not loaded yet" in src:
        return None
    # About 3.6 characters per token, measured on this prompt and roster.
    need = int((len(system or "") + len(json.dumps(tools))) / 3.6)
    if need < window:
        return None
    return ("This model is running with a {:,}-token context window. The shortest "
            "request SYNAPSE can send is about {:,} tokens, so the model server cuts "
            "it. Load the model with a larger context, 8,192 tokens or more.").format(
                window, need)



#: Counted as work by the reply checks, but they write nothing into the scene.
_NOT_THE_SCENE = frozenset({"synapse_decide", "synapse_propose_graph",
                            "synapse_memory_write", "synapse_add_memory"})


def cut_call_text(name, cut):
    """What the model is told about a call it did not finish (round 3)."""
    name = name or "the tool"
    if (cut or {}).get("reason") == "length_after":
        # The call arrived whole, but the reply ended at its limit right after it.
        return ("Not run: your reply ended at its length limit right after this %s call, "
                "so it may not be the call you meant to send. Nothing ran in Houdini. Send "
                "it again." % name)
    if (cut or {}).get("reason") == "length":
        why = ("your reply reached its length limit after %d characters of its arguments"
               % int((cut or {}).get("chars") or 0))
    else:
        why = "its arguments were not valid JSON"
    return ("Not run: the %s call was cut off -- %s. Nothing ran in Houdini. Send the "
            "call again, complete; if it is long, split it into smaller calls." % (name, why))


class ClaudeWorker(QThread):
    """Background worker that streams Claude API responses with tool-use loops.

    Signals:
        token_received(str):  Individual text tokens for streaming display.
        stream_done():        Conversation loop completed successfully.
        stream_error(str):    Error message on failure.
        tool_requested(object): Emits a ToolRequest for main-thread execution.
        tool_status(str, str, str):  (tool_name, status, summary) -- status is "running"/"done"/"error".
        render_receipt(object): RETINA T0 perception event for a render tool
            (or None — an honest 'no receipt'). Computed here on the worker
            thread, where the manifest + EXR-header file I/O belongs.
        render_check_due(object): a finished render the firefly check should look
            at (panel/render_check.py). Emitted only when a worker is set up; the
            panel runs the check, because this thread ends with the turn.
        integrity_updated(object): The session IntegrityBlock roll-up
            (``SessionIntegrityTracker.summary()`` dict) after each tracked
            result — the panel's "what changed" / fidelity readout (Mile 4).
    """

    token_received = Signal(str)
    stream_done = Signal()
    stream_error = Signal(str)
    tool_requested = Signal(object)
    tool_status = Signal(str, str, str)
    render_receipt = Signal(object)
    render_check_due = Signal(object)
    integrity_updated = Signal(object)
    activity_changed = Signal(str)

    #: The turn's self-check record (panel/turn_check.py). None until a turn
    #: has ended; set beside the ledger row by _record_turn_check.
    last_turn_check = None
    last_shot = ""             # one line on the shot, from _shot_after
    layer_said = None          # from _own_layer: what the panel says under the reply, None when it didn't run

    def __init__(
        self,
        messages: list[dict],
        system_prompt: str = "",
        parent=None,
        tools: list[dict] | None = None,
        enforce_worker_policy: bool = True,
        provider=None,
    ) -> None:
        super().__init__(parent)
        self._messages: list[dict] = copy.deepcopy(messages)
        self._wrote_from = len(self._messages)      # what this turn adds starts here
        self._terminal_lock = threading.Lock()
        self._terminal_messages = None
        self._system: str = system_prompt
        # Autonomous worker: advertise only the allowlisted tool subset so the
        # LLM never sees a denied tool. enforce_worker_policy gates the
        # dispatch-side check (the load-bearing security boundary).
        self._enforce_worker_policy: bool = enforce_worker_policy
        self._tools: list[dict] = (
            tools if tools is not None else get_anthropic_tools_for_worker()
        )
        self._abort: bool = False
        # Off-main ToolExecutor for the bridge-DOWN fallback. Built lazily on
        # first use (on this worker thread) — the panel wires its own executor
        # to the tool_requested signal for the synchronous Qt slot path, but
        # this worker has no handle to that instance (the wiring lives in
        # synapse_panel.py, outside this module). A dedicated executor is safe:
        # execute_tool_off_main calls _dispatch directly (no Qt signal/slot),
        # and handler.handle's hou.* work routes through run_on_main regardless
        # of which ToolExecutor instance owns the handler.
        self._offmain_executor = None
        # F2 (2026-08-14): consecutive abandoned (main-thread timeout) attempts,
        # keyed by (tool_name, canonical input). Retries are new tool-use
        # iterations, so they bypass the WS stall gate's judgment — this is the
        # one hop that carries that information back into the retry path.
        self._retry_abandons: dict = {}
        # TT-8: len(result_misses(...)) of the last result _execute_tool_block
        # read, or None when it read none. The conversation loop copies it into
        # the usage-ledger row; it never enters the tool_result the model sees.
        self._last_tool_misses = None
        # The engine for this turn. Defaults to the Claude floor; the panel
        # passes a selected provider for the multi-provider switch. Transport +
        # request/response translation live in the provider — the loop below is
        # engine-neutral (it consumes normalized Anthropic-shaped blocks).
        self._provider = provider if provider is not None else _build_provider()
        from synapse.model_access import capture_scope
        self._model_scope = getattr(self._provider, "_model_scope", None) or capture_scope()
        self._provider._model_scope = self._model_scope
        self._shadow_job = None
        self._shadow_started = False
        self._tools = self._drop_capture_if_blind(self._tools)

    def _drop_capture_if_blind(self, tools):
        """Keep houdini_capture_viewport out of a text-only model's roster.

        10/1 live take: deepseek-v4.1-flash (no vision) called the capture
        twice, then told the artist it could not see it and printed a temp
        path. Same capability decision vision_attach uses at dispatch, so a
        vision model's roster is unchanged.
        """
        try:
            from .vision_attach import model_can_see
            checked = self._checked_vision()
            can_see = (checked if type(checked) is bool else
                       model_can_see(getattr(self._provider, "model_identity", "") or ""))
        except Exception as exc:  # noqa: BLE001 -- unknown: leave the roster as is
            logger.debug("capture roster check skipped: %s", exc)
            return tools
        if can_see or not tools:
            return tools
        return [tool for tool in tools if tool.get("name") != "houdini_capture_viewport"]

    def _fit_roster_to_window(self, tools):
        """A small local model gets the short roster (worker_policy).

        Runs on the worker thread: the Ollama window lookup is an HTTP call
        to the daemon, made once per provider instance. Any failure keeps
        the roster as it is."""
        try:
            from .worker_policy import fit_roster_to_window
            from .worker_policy import SMALL_WINDOW_TOKENS
            lookup = getattr(self._provider, "context_window", None)
            window = lookup() if callable(lookup) else None
            reported = window
            if window is None:
                # Nobody reports this model's window. A provider may say to
                # treat it as small (a local custom endpoint).
                assumed = getattr(self._provider, "small_window_assumed", None)
                if callable(assumed) and assumed():
                    window = SMALL_WINDOW_TOKENS
            fitted = fit_roster_to_window(tools, window)
            # A compacted roster means a small window: inspect_node replies
            # are compacted too (introspection.inspect_node_detail compact).
            self._compact_inspect = (
                isinstance(window, int) and not isinstance(window, bool)
                and 0 < window <= SMALL_WINDOW_TOKENS)
            # Kept for _messages_for_send: every request is fitted to this window.
            # Only a window the provider REPORTS is used. An assumed one (it
            # only picks the short roster and the small system prompt that goes
            # with it, below) and the default a model reports while
            # it is not loaded yet are not the model's window: history cut to
            # them stays cut on a model that could hold it. For those the
            # service's own refusal names the window (_refit_after_overflow).
            source = getattr(self._provider, "context_window_source", None)
            source = source() if callable(source) else source
            placeholder = isinstance(source, str) and _NOT_LOADED_SOURCE in source
            self._window = None if placeholder else reported
        except Exception as exc:  # noqa: BLE001 -- unknown: leave the roster as is
            logger.debug("roster fit skipped: %s", exc)
            return tools
        try:
            # 12-09: the small static prompt (panel/system_prompt_small.py)
            # travels with the short roster, never without it: its text leans
            # on the short roster's tool text. The scene lines follow it.
            from .system_prompt_small import select_system_prompt
            from .worker_policy import short_roster_applies
            system = getattr(self, "_system", "")
            short = short_roster_applies(tools, window)
            small = select_system_prompt(system, window) if short else system
            if small != system:
                self._system = small
                logger.info("Model window %s tokens: small system prompt "
                            "(%d of %d characters)", window, len(small), len(system))
        except Exception as exc:  # noqa: BLE001 -- unknown: leave the prompt as is
            logger.debug("small system prompt skipped: %s", exc)
        try:
            from .worker_policy import TINY_WINDOW_TOKENS
            if (isinstance(window, int) and not isinstance(window, bool)
                    and 0 < window <= TINY_WINDOW_TOKENS):
                from .system_prompt import without_context_guidance
                system = getattr(self, "_system", "")
                shorter = without_context_guidance(system)
                if shorter != system:
                    self._system = shorter
                    logger.info(
                        "Model window %s tokens: system prompt sent without "
                        "the network guidance (%d of %d characters)",
                        window, len(shorter), len(system))
        except Exception as exc:  # noqa: BLE001 -- unknown: leave the prompt as is
            logger.debug("system prompt fit skipped: %s", exc)
        if len(fitted) != len(tools):
            logger.info("Model window %s tokens: offering %d of %d tools",
                        window, len(fitted), len(tools))
            try:
                # The prompt names tools by habit; some are not offered now.
                system = getattr(self, "_system", "")
                note = _SHORT_ROSTER_NOTE
                if any(t.get("name") == "synapse_find_tool" for t in fitted):
                    # The gateway is on: other permitted tools are reachable.
                    note = ("\n\nOther permitted tools are not in your list but can "
                            "be reached: synapse_find_tool finds one, synapse_call_tool "
                            "runs it. Where an instruction above names a tool that "
                            "neither reaches, say it is not available with this model.")
                if isinstance(system, str) and system and note not in system:
                    self._system = system + note
            except (TypeError, AttributeError) as exc:  # leave the prompt as is
                logger.debug("short roster note skipped: %s", exc)
        try:
            self._window_warning = _window_too_small(
                window, getattr(self._provider, "context_window_source", None),
                getattr(self, "_system", ""), fitted)
        except (TypeError, ValueError, AttributeError) as exc:  # the warning is advice only
            logger.debug("window check skipped: %s", exc)
        try:
            from synapse.panel.named_node import name_what_is_there
            name_what_is_there(self)
            from synapse.panel import both_halves
            both_halves.prepare(self)
        except Exception:  # noqa: BLE001 -- the prompt stays as it was
            logger.warning("what the request asks about was not added", exc_info=True)
        try:
            from synapse.panel import counted
            counted.prepare(self)
        except Exception:  # noqa: BLE001 -- the model can still look for itself
            logger.warning("the finished scene was not counted", exc_info=True)
        try:
            from synapse.panel.read_first import prepare
            prepare(self)
        except Exception:  # noqa: BLE001 -- the model can still look for itself
            logger.debug("the scene was not read ahead of the question", exc_info=True)
        try:
            from synapse.panel.material_home import prepare as look_at_materials
            look_at_materials(self)
        except Exception:  # noqa: BLE001 -- the model can still look for itself
            logger.debug("the stage's materials were not looked at", exc_info=True)
        try:
            # L3 (12-09): a reported small window is sent an append-only view
            # of the conversation (panel/history_view.py). The scene lines in
            # the system prompt change between requests and the system prompt
            # comes first, so they move to the artist's message they came with.
            from synapse.panel import history_view as _hv
            self._stable_history = _hv.applies(getattr(self, "_window", None))
            if self._stable_history:
                rest, scene = _hv.split_scene(getattr(self, "_system", ""))
                if scene:
                    self._system, self._scene_note = rest, scene
        except Exception as exc:  # noqa: BLE001 -- unknown: the per-request fit stays
            logger.debug("append-only history skipped: %s", exc)
            self._stable_history = False
        return fitted

    # -- scene recipes and receipts (scene_recipes/panel_turn.py) -----------

    def _turn_tools(self, full, short):
        """A shortened list also gets the few tools this request is about (turn_tools).
        A tiny window keeps the list it was measured with."""
        from synapse.panel.worker_policy import TINY_WINDOW_DROPS
        names = {t.get("name") for t in short}
        if len(short) >= len(full) or not names & set(TINY_WINDOW_DROPS):
            return short
        from synapse.panel.turn_tools import fit
        return fit(full, short, self._messages)

    def _offer_recipes(self, tools):
        """Runs after the roster is fitted: that step rewrites the build tool's text."""
        from synapse.scene_recipes.surface import enabled
        if not enabled():
            return tools
        from synapse.scene_recipes.panel_turn import offer
        return offer(tools)

    def _turn_watch(self):
        """This turn's recipe and receipt watch; None when setups are switched off."""
        from synapse.scene_recipes.surface import enabled
        if not enabled():
            return None
        if getattr(self, "_recipe_watch", None) is None:
            from synapse.scene_recipes.panel_turn import TurnWatch
            self._recipe_watch = TurnWatch()
        return self._recipe_watch

    def _own_layer(self, made=(), receipt=False):
        """SYNAPSE's new work goes on its layer, when the scene has one. Ahead of the closing read, so the receipt
        says where things are. ``receipt``: a build already gave its own, and the words for it are returned."""
        if self.layer_said is not None:
            return ""
        try:
            scope = getattr(self, "_request_scope", None)
            made = list(dict.fromkeys([*made, *(scope.created() if scope is not None else ())]))
            watch = getattr(self, "_recipe_watch", None)
            before = watch.had() if watch is not None else None
            if made or before is not None:
                from synapse.panel import record_action
                said = record_action.from_worker(made, receipt, before)
                self.layer_said = "" if receipt else said
                return said
        except Exception:  # noqa: BLE001 -- the panel tries once more when the turn has ended
            logger.debug("new work was not put on SYNAPSE's layer yet", exc_info=True)
        return ""

    def _shot_after(self, watch, unread=True):
        """What the scene holds after a turn that could change it, or None. Shown to the
        artist only. The panel puts ``last_shot`` under its count of changes. Without
        ``unread``, None too when the shot could not be read."""
        self.last_shot = ""
        if watch is None or not watch.changing or self._abort:
            return None
        scene = watch.shot_scene()
        if scene is None:
            return None
        from synapse.panel import look
        text, self.last_shot = look.shot(
            [p for some in look.paths(watch.changes).values() for p in some], scene, unread,
            getattr(watch, "after", None))
        return text or None

    # -- sight: what the turn changed in the picture (synapse/sight/turn.py) --

    def _look_before(self):
        """The viewport ahead of this turn's first change. Does nothing while sight is off."""
        from synapse.sight.turn import TurnSight
        if getattr(self, "_sight", None) is None:
            self._sight = TurnSight()
        self._sight.before()

    def _look_after(self, changes=()):
        """The receipt's "In the picture" block, or None. Shown to the artist only: it
        is stored as a line under the reply, which no model is sent."""
        sight = getattr(self, "_sight", None)
        if sight is None:
            return None
        from synapse.panel import look
        return look.block(sight.closing(cancelled=self._abort, **look.paths(changes))) or None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _messages_for_send(self, system):
        """The conversation as this request sends it: fitted to the model's
        context window (core.tool_results.fit_history_to_window). The stored
        conversation is not changed, so a model with a larger window still
        gets all of it. An unknown window, or any failure, sends it whole.

        A reported small window gets the append-only view instead
        (panel/history_view.py): what was sent is not rewritten from one
        request to the next, so the model server's prompt cache holds."""
        try:
            from synapse.core.tool_results import fit_history_to_window, history_chars
            overhead = len(system) if isinstance(system, str) else 0
            overhead += len(json.dumps(self._tools, default=str)) if self._tools else 0
            if getattr(self, "_stable_history", False):
                from synapse.panel import history_view as _hv
                window = getattr(self, "_window", None)
                view = getattr(self, "_history_view", None)
                if _hv.applies(window):
                    if view is None:
                        view = _hv.HistoryView(window, overhead)
                        view.adopt(self._messages)
                        typed_to = getattr(self, "_typed_to", None)     # saved_reasons.open_records
                        view.add_scene(self._messages[:typed_to] if isinstance(typed_to, int) else self._messages,
                                       getattr(self, "_scene_note", None))
                        self._history_view = view
                    fitted = view.request(self._messages)
                    self._sent_chars = (history_chars(fitted), overhead)
                    return fitted
            fitted = fit_history_to_window(
                self._messages, getattr(self, "_window", None), overhead,
                getattr(self, "_fit_cap_chars", None))
            # What _refit_after_overflow works from if the service refuses this.
            self._sent_chars = (history_chars(fitted), overhead)
            if fitted is not self._messages:
                logger.info(
                    "Model window %s tokens: conversation shortened for this "
                    "request (%d of %d messages sent)",
                    getattr(self, "_window", None), len(fitted), len(self._messages))
            return fitted
        except Exception as exc:  # noqa: BLE001 -- unknown: send it whole
            logger.debug("history fit skipped: %s", exc)
            return self._messages

    def _refit_after_overflow(self, exc, tries):
        """True when a request the service refused as larger than the model's
        window should be sent again, fitted tighter.

        The fit is an estimate; the refusal carries the service's own count.
        The window it names replaces the one SYNAPSE had, and what was sent
        is cut by the share the count says has to go
        (core.tool_results.cap_after_refusal). False when the task was
        stopped, after ``_OVERFLOW_REFITS`` tries, and when the tighter fit
        would send nothing less (there is nothing left to cut)."""
        from synapse.core.tool_results import cap_after_refusal, fit_history_to_window, history_chars
        from synapse.model_access import ContextWindowExceeded
        if not isinstance(exc, ContextWindowExceeded) or tries >= _OVERFLOW_REFITS:
            return False
        if getattr(self, "_abort", False):
            return False
        view = getattr(self, "_history_view", None)
        if view is not None and getattr(self, "_stable_history", False):
            # The append-only view compacts once, from the service's count,
            # and stays compacted (panel/history_view.py).
            changed = view.refused(self._messages, exc.request_tokens, exc.window_tokens)
            if exc.request_tokens and exc.window_tokens:
                self._window = view.window
            if changed:
                logger.info("Model service refused the request for size (%s of %s tokens); "
                            "history compacted", exc.request_tokens, exc.window_tokens)
            return changed
        sent = getattr(self, "_sent_chars", None)
        if not sent or sent[0] <= 0:
            return False
        request, window = exc.request_tokens, exc.window_tokens
        if request and window:
            self._window = window
        cap = cap_after_refusal(sent[0], sent[1], request, window)
        tighter = fit_history_to_window(self._messages, getattr(self, "_window", None), sent[1], cap)
        if history_chars(tighter) >= sent[0]:
            return False
        self._fit_cap_chars = cap
        logger.info("Model service refused the request for size (%s of %s tokens); "
                    "fitting the conversation again within %d characters",
                    request, window, cap)
        return True

    def abort(self) -> None:
        """Signal the worker to stop at the next safe point."""
        self._abort = True
        self._model_scope.active = False
        grant = getattr(self._provider, "_model_grant", None)
        if grant is not None:
            grant.release()

    def get_messages(self) -> list[dict]:
        """Return a copy of the current message history.

        Useful for the panel to sync conversation state after tool loops
        have appended assistant/user messages.
        """
        return copy.deepcopy(self._messages)

    def _begin_shadow_measurement(self):
        """One non-joining observation, on the worker thread, for this task."""
        if self._shadow_started or self._abort:
            return
        self._shadow_started = True
        try:
            from synapse.jev.panel_routing import start_shadow
            self._shadow_job = start_shadow(
                self._messages, scope=self._model_scope,
                provider=getattr(self._provider, "id", None),
                model=getattr(self._provider, "model_identity", None),
                should_abort=lambda: self._abort or not self._model_scope.active)
        except Exception:
            # Optional measurement can never prevent the selected model working.
            self._shadow_job = None

    def get_terminal_messages(self):
        """Copy the published terminal transcript, or None while it is live."""
        with self._terminal_lock:
            return copy.deepcopy(self._terminal_messages)

    def _name_replies(self):
        """Keep the model's name with each reply of this turn (panel/history_view.py)."""
        from synapse.panel.history_view import name_the_model
        name_the_model(self._messages, getattr(self, "_wrote_from", len(self._messages)),
                       getattr(self._provider, "model_identity", None))

    def _publish_terminal_messages(self, outcome):
        """Finish history before Qt can deliver a terminal signal to the panel."""
        with self._terminal_lock:
            if self._terminal_messages is not None:
                return
            if outcome in ("stopped", "error"):
                from synapse.core import scene_tie
                left = scene_tie.is_cut(self)
                reason = ("The artist opened another scene, which stopped the previous task." if left
                          else "The artist stopped the previous task." if outcome == "stopped"
                          else "The previous task ended with an error before completion.")
                self._messages.append({
                    "role": "user",
                    "content": (
                        "[SYNAPSE task status] " + reason +
                        " Recorded tool results describe only the outcomes received."
                        " Ending this task does not undo any effects."
                        " An operation without a confirmed result may still be finishing;"
                        " inspect unknown outcomes before retrying. Do not continue the"
                        " unfinished plan unless the artist asks again. Follow the next user request."
                    ),
                })
                from synapse.panel.history_view import ERROR_LINE, LEFT_LINE, NO_ERROR_TEXT, STOPPED_LINE, keep_line
                keep_line(self._messages, LEFT_LINE if left else STOPPED_LINE if outcome == "stopped" else
                          ERROR_LINE % (getattr(self, "_error_text", None) or NO_ERROR_TEXT), by="panel")
            self._name_replies()
            self._terminal_messages = copy.deepcopy(self._messages)
            view = getattr(self, "_history_view", None)
            if view is not None:
                try:
                    # L3: the next request finds this conversation's scene
                    # lines and compactions (panel/history_view.py).
                    view.finish(self._messages)
                except Exception as exc:  # noqa: BLE001 -- the next request starts a new record
                    logger.debug("history view not recorded: %s", exc)

    # ------------------------------------------------------------------
    # QThread entry point
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Entry point executed on the background thread."""
        outcome = "error"
        error_message = None
        # One record per artist request of the nodes it created: the unlock
        # and delete rules read it (core/request_scope.py).
        from synapse.core import request_scope as _request_scope
        self._request_scope = _request_scope.begin("panel")
        # The panel tied it to the scene at Send. Every step looks at that first (core/scene_tie.py).
        from synapse.core import scene_tie as _scene_tie
        if getattr(self, "_scene_tie", None) is None:
            self._scene_tie = _scene_tie.Tie()
        _scene_tie.name(self._request_scope.token, self._scene_tie)
        with _scene_tie.during(self._scene_tie):
            outcome, error_message = self._run_request(outcome, error_message, _request_scope)
        if outcome == "completed":
            self.stream_done.emit()
        elif outcome == "error":
            from synapse.panel.history_view import NO_ERROR_TEXT
            self.stream_error.emit(error_message or NO_ERROR_TEXT)

    def _run_request(self, outcome, error_message, _request_scope):
        """The request itself. Returns how it ended, and the words of an error."""
        from synapse.panel import read_first
        read_first.begin(self)
        self._describe_request()
        try:
            # Key resolution is the provider's concern (Anthropic → hou.secure /
            # ANTHROPIC_API_KEY; Gemini → GEMINI_API_KEY). On a missing key the
            # provider supplies the human-facing message — surfaced, never silent.
            api_key = self._provider.resolve_key()
            if not api_key:
                error_message = self._provider.key_error_message()
            else:
                self._tools = self._offer_recipes(self._turn_tools(
                    self._tools, self._fit_roster_to_window(self._tools)))
                from synapse.panel.saved_reasons import open_records
                open_records(self)
                from synapse.panel.truth_gate import open_scene
                open_scene(self)
                self._conversation_loop(api_key)
                outcome = "completed"
                if not self._abort:
                    self._say_if_silent()

        except Exception as exc:
            logger.exception("ClaudeWorker fatal error")
            error_message = str(exc)
            if getattr(self, "_window_warning", None):
                error_message = "%s %s" % (error_message, self._window_warning)
        finally:
            from synapse.core import scene_tie
            if self._abort or outcome == "error" and scene_tie.is_cut(self):
                self._abort = True
                outcome = "stopped"
            _request_scope.end(getattr(self, "_request_scope", None))
            self._request_scope = None   # a call after the turn has no record
            if outcome == "error":
                if not error_message:       # an exception with no words of its own
                    from synapse.panel.history_view import NO_ERROR_TEXT
                    error_message = NO_ERROR_TEXT
                error_message = "%s %s" % (error_message, self._scene_after_stop())
            self._error_text = error_message
            self._publish_terminal_messages(outcome)
            self._model_scope.active = False
            grant = getattr(self._provider, "_model_grant", None)
            if grant is not None:
                grant.release()
        return outcome, error_message

    def _say_if_silent(self) -> None:
        """A finished turn with no text at all would leave the artist waiting."""
        from synapse.panel.history_view import keep_line, lines_of
        if self._messages and lines_of(self._messages[-1]):
            return              # the ending said why ("I ran out of response budget ...")
        turn = self._messages[getattr(self, "_wrote_from", len(self._messages)):]
        for message in turn:
            if message.get("role") != "assistant":
                continue
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                return
            if isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").strip()
                    for b in content):
                return
        line = "The model sent an empty reply. %s" % self._scene_after_stop()
        self.token_received.emit(line)
        keep_line(self._messages, line)

    def _scene_after_stop(self) -> str:
        """One sentence for an error or an empty reply: did this request change the scene?"""
        try:
            from synapse.panel.truth_gate import TruthGate
            from synapse.panel.claim_check import NO_BACKING_TOOLS, _changes_scene
            from synapse.panel.progress_watch import effective_call
            # A failed gateway call is judged by the tool it ran. A proposal or a
            # saved note is not the scene.
            ran = [c for c in TruthGate(self, None)._ran()
                   for name in (effective_call(c)[0],)
                   if name not in NO_BACKING_TOOLS | _NOT_THE_SCENE and _changes_scene(name)]
        except Exception as exc:  # noqa: BLE001 -- unknown is said, not guessed
            logger.debug("scene-after-stop unavailable: %s", exc)
            return "Check the network before you send it again: the scene may have changed."
        if not ran:
            return "This request changed nothing in the scene."
        word = "may have" if all(c.get("is_error") for c in ran) else "had already"
        return ("SYNAPSE %s changed the scene before this. Check the network, or Ctrl+Z, before you "
                "send it again: sending it again may make things twice." % word)

    # ------------------------------------------------------------------
    # Core conversation loop
    # ------------------------------------------------------------------

    def _conversation_loop(self, api_key: str) -> None:
        """Repeat API calls until Claude stops requesting tools.

        Each iteration:
          1. Stream one API response, accumulating content blocks.
          2. If stop_reason is "tool_use", execute all tool calls on the
             main thread, append results, and loop.
          3. If stop_reason is "end_turn" or "max_tokens", return.

        BP9-WORKER: the loop body lives in ``_run_turns`` and reports into
        ``ledger``; the ``finally`` below writes ONE row to the usage ledger
        (``turns.jsonl``) no matter which of the loop's exits fired. The row
        is written on this worker thread, never on the Qt thread, and never
        through synapse.log. A disk error is swallowed: the ledger is
        bookkeeping and must not surface to the artist as ``stream_error``.
        """
        ledger = {
            "provider": getattr(self._provider, "id", None),
            "model": getattr(self._provider, "model_identity", None),
            "turns": 0,
            "tool_calls_total": 0,
            "tools": [],            # [{"name", "is_error", "misses"}] in dispatch order;
                                    # misses: int count from result_misses, None = unmeasured
            "stream_ms": [],        # perf_counter wall ms per provider.stream()
            "llm_timings": [],      # per stream(): llama.cpp timings (prompt_n, cache_n,
                                    # prompt_ms, predicted_n, predicted_ms) or None
            "sampling": None,       # what the request asked for and what the server runs with
            "tool_ms": [],          # measured tool dispatch wall times, including errors
            "worker_first_token_ms": None,  # from this worker loop, not from the UI click
            "worker_ms": None,
            "task_id": getattr(getattr(self, "_model_scope", None), "task_id", None),
            "stop_reason": None,
            "outcome": "error",     # completed | stopped | error | cap_hit | truncated | no_progress
            "wrap_up": None,        # cap_hit only: answered | closed (see the last round below)
            "cap": None,            # cap_hit only: rounds | time | tokens
        }
        # test_first_session_panel.py execs this method's AST ALONE with only
        # USAGE_SINK / _MAX_TOOL_ITERATIONS / logger bound, so the loop body is a
        # closure here (not a sibling method) and reads the clock through
        # globals(): a missing ``time`` degrades to an unmeasured (None) stream
        # wall time instead of a NameError inside the artist's turn.
        _perf = getattr(globals().get("time"), "perf_counter", None)
        # ML report item 2 (2026-12-12): the sampling this turn ran with, so a
        # seat run and a bench run can be compared. "sent" is what the request
        # asked for ({} = the server's defaults); "server" is what a local
        # llama.cpp server reports in /props; max_tokens is the reply cap the
        # request carries, beside the reply room the history fitter keeps.
        try:
            from synapse.core.tool_results import _FIT_REPLY_TOKENS as _reply_room
            _sent = getattr(self._provider, "_sampling_params", None)
            _server = getattr(self._provider, "server_sampling", None)
            from synapse.panel.sampling_ledger import sampling_record
            ledger["sampling"] = sampling_record(
                _sent() if callable(_sent) else None,
                _server() if callable(_server) else None,
                getattr(self._provider, "_max_tokens", None), _reply_room)
        except Exception as exc:  # noqa: BLE001 -- bookkeeping only; never fails a turn
            logger.debug("ledger sampling not recorded: %s", exc)
            ledger["sampling"] = None
        _worker_t0 = _perf() if _perf is not None else None

        # R3 (10/1): narration streamed by successive model turns (between tool
        # calls) used to be glued together ("stageinstead", "full picture.The
        # lane"). The first text of a later turn now starts a new paragraph.
        _narration = {"any": False, "this_turn": False}

        # 10/2: the round cap used to end a turn on the model's narration of a
        # tool call that never ran ("Let me check the collider..."), so the
        # artist's reply stopped mid-thought. The last round now carries this
        # directive in the system prompt (the one field every provider takes,
        # and it leaves the history untouched), and a tool call that comes
        # anyway is not executed: the turn closes with a line that says so.
        # Locals, not module globals: test_first_session_panel execs this
        # method alone with only USAGE_SINK / _MAX_TOOL_ITERATIONS / logger.
        _last_round_directive = (
            "This is the last model round for this request: its tool budget is "
            "used up, so no tool will run. Do not call a tool. Answer the artist "
            "now from the results above: what you did, what you did not do or "
            "could not verify, and what to ask next.")

        # A2 (10/4): the round count was the only ceiling on a turn. One turn ran
        # 15 minutes and read 5.77 million input tokens before round 25 stopped
        # it. A turn now also ends on a wall-clock budget and an input-token
        # budget, the same way the round cap ends it: one last model round with
        # the directive above and no tools. 0 switches a budget off. Read
        # through globals() for the same reason as the clock (see _perf).
        _os = globals().get("os")

        def _budget(raw, default):
            try:
                value = float(raw) if str(raw).strip() else default
            except ValueError:
                value = default
            return value if value > 0 else None

        _budget_s = _budget(
            os.environ.get("SYNAPSE_TURN_BUDGET_S", "") if _os is not None else "", 600.0)
        _budget_tokens = _budget(
            os.environ.get("SYNAPSE_TURN_BUDGET_TOKENS", "") if _os is not None else "",
            3000000.0)

        def _spent():
            """The budget this turn has used up: None, "time" or "tokens"."""
            if (_budget_s is not None and _perf is not None and _worker_t0 is not None
                    and _perf() - _worker_t0 >= _budget_s):
                return "time"
            snapshot = getattr(USAGE_SINK, "snapshot", None)
            if _budget_tokens is not None and callable(snapshot):
                used = (snapshot() or {}).get("input_tokens")
                # None is UNKNOWN (the engine reported no usage), never 0.
                if isinstance(used, (int, float)) and used >= _budget_tokens:
                    return "tokens"
            return None

        def _closing_line(narrated, cap="rounds"):
            from synapse.panel.history_view import CAP_PREFIX
            if cap == "time":
                used_up = "reached its time budget of %d seconds" % _budget_s
            elif cap == "tokens":
                used_up = "reached its budget of {:,} input tokens".format(int(_budget_tokens))
            else:
                used_up = "used all %d of its tool rounds" % _MAX_TOOL_ITERATIONS
            return (CAP_PREFIX + "%s%s. "
                    "Nothing changed after the last tool result. Send the request "
                    "again to continue from the scene as it is now."
                    % (used_up,
                       ", so that last step did not run" if narrated
                       else " before I could answer"))

        def _note_first_token(text):
            if text and ledger["worker_first_token_ms"] is None and _worker_t0 is not None:
                ledger["worker_first_token_ms"] = round((_perf() - _worker_t0) * 1000., 3)

        def _emit_token(text):
            _note_first_token(text)
            if text and not _narration["this_turn"]:
                if _narration["any"]:
                    self.token_received.emit("\n\n")
                _narration["any"] = _narration["this_turn"] = True
            self.token_received.emit(text)

        # 5.108: a sentence that claims a change no call made is held before it is
        # shown (panel/truth_gate.py). None for a stand-in worker without one.
        _open_gate = getattr(self, "_truth_gate", None)
        gate = _open_gate(_emit_token) if callable(_open_gate) else None

        def _stream_token(text):
            if gate is None:
                _emit_token(text)
                return
            _note_first_token(text)
            gate.feed(text)

        # 5.106: recipes and receipts. None unless SYNAPSE_SCENE_RECIPES is on.
        _open_watch = getattr(self, "_turn_watch", None)
        recipe_watch = _open_watch() if callable(_open_watch) else None

        def _run_turns() -> str:
            """The conversation loop proper. Returns the outcome label; raises
            propagate (the ledger row then keeps ``outcome="error"``)."""
            tool_calls_total = 0   # L9: tool calls across the whole turn-loop
            # W5-PANEL item 3: open a fresh per-task usage receipt keyed to the
            # SELECTED model, so the Token tab shows THIS task's spend, not a lifetime
            # total. model_identity is the provider's own name for the engine; the
            # provider id (J2) is what the face names in "not reported by <provider>"
            # and what model_facts prices by. The sink's SESSION half keeps running.
            if USAGE_SINK is not None:
                try:
                    USAGE_SINK.begin_task(getattr(self._provider, "model_identity", None),
                                          provider=getattr(self._provider, "id", None))
                except Exception:
                    pass
            context_recorded = False   # J2: the window is looked up once per task
            # L4 (12-09): a turn that has stopped changing the scene ends in
            # words before the round cap (panel/progress_watch.py).
            try:
                from synapse.panel.progress_watch import ProgressWatch
                watch = ProgressWatch()
            except Exception as exc:  # noqa: BLE001 -- unloadable: no early stop
                logger.debug("no-progress watch unavailable: %s", exc)
                watch = None
            # Round 3: rounds in a row made only of cut calls. Cut calls never
            # reach the watch, so without this stop a model that keeps running
            # out of reply budget would spend every round to the cap.
            cut_rounds, cut_reasons = 0, []
            try:
                from synapse.panel.progress_watch import CUT_ROUNDS as cut_rounds_stop
            except ImportError:   # unloadable: the same default
                cut_rounds_stop = 2
            for iteration in range(_MAX_TOOL_ITERATIONS):
                ledger["turns"] = iteration + 1
                _narration["this_turn"] = False
                cap = "rounds" if iteration == _MAX_TOOL_ITERATIONS - 1 else _spent()
                last_round = cap is not None
                if last_round:
                    ledger["cap"] = cap
                if self._abort:
                    return "stopped"

                if iteration == 0:
                    begin_shadow = getattr(self, "_begin_shadow_measurement", None)
                    if callable(begin_shadow):
                        begin_shadow()

                system = self._system
                tail_note = None
                directives = [_last_round_directive] if last_round else []
                if gate is not None:
                    if gate.note:
                        directives.insert(0, gate.note)
                    gate.begin_round()
                if directives and isinstance(system, str):
                    if getattr(self, "_stable_history", False):
                        # L3: the system prompt stays byte-identical; the
                        # directive rides after the history, in this request only.
                        tail_note = "\n\n".join(directives)
                    else:
                        system = "\n\n".join(([system] if system else []) + directives)

                self.activity_changed.emit("Waiting for model response…")
                # Fitted to the model's window for this request; the stored
                # conversation stays whole. A request the service still refuses
                # for size is fitted again from the service's own count.
                # (getattr: stand-in workers in tests.)
                from synapse.model_access import ModelRequestFailed as _ModelRequestFailed
                fit_history = getattr(self, "_messages_for_send", None)
                refit = getattr(self, "_refit_after_overflow", None)
                overflow_tries = 0
                name_replies = getattr(self, "_name_replies", None)
                if callable(name_replies):
                    name_replies()      # before a compaction takes this turn's messages in
                while True:
                    to_send = fit_history(system) if callable(fit_history) else self._messages
                    # The one place every request passes, whatever the provider or
                    # window: an ending SYNAPSE wrote is not sent as the model's
                    # own words (it copied them, 5.105.7 seat run).
                    from synapse.panel.history_view import neutral_endings as _neutral_endings
                    to_send = _neutral_endings(to_send)
                    if tail_note:
                        to_send = list(to_send) + [{"role": "user", "content": [
                            {"type": "text", "text": tail_note}]}]
                    from synapse.panel.own_line import Filter as _NoteFilter, without_in as _without_note
                    words = _NoteFilter(_stream_token)
                    try:
                        stream_t0 = _perf() if _perf is not None else None
                        try:
                            stop_reason, content_blocks = self._provider.stream(
                                messages=to_send,
                                tools=self._tools,
                                system=system,
                                api_key=api_key,
                                emit_token=words.feed,
                                should_abort=lambda: self._abort,
                            )
                            words.settle()
                            if isinstance(content_blocks, list):
                                content_blocks = _without_note(content_blocks)
                        except Exception:
                            words.settle()
                            if gate is not None:
                                gate.settle()       # the words that did arrive
                            raise
                        finally:
                            ledger["stream_ms"].append(
                                round((_perf() - stream_t0) * 1000.0, 3)
                                if stream_t0 is not None else None)
                            ledger["llm_timings"].append(
                                getattr(self._provider, "last_timings", None))
                            # A interrupted/failed stream can already have measured tokens.
                            if USAGE_SINK is not None:
                                try:
                                    USAGE_SINK.add(getattr(self._provider, "last_usage", None))
                                    report = getattr(USAGE_SINK, "set_reported_model", None)
                                    if callable(report):
                                        report(getattr(self._provider, "reported_model", None))
                                except Exception:
                                    pass  # A display meter must not mask a request failure.
                        # Accepted. The cap a refusal set was for this request;
                        # the next one starts from the window again.
                        self._fit_cap_chars = None
                        view = getattr(self, "_history_view", None)
                        if view is not None:
                            # L3: the server's own count calibrates when to compact.
                            view.accepted(getattr(self._provider, "last_usage", None))
                            ledger["history_compactions"] = view.compactions
                        break
                    except _ModelRequestFailed as exc:   # only a size refusal is retried
                        if not callable(refit) or not refit(exc, overflow_tries):
                            raise
                        overflow_tries += 1

                # Fold this call's real usage into the task total BEFORE the abort
                # check — those tokens were billed even if the turn is aborting, and
                # the provider publishes last_usage on abort too (anthropic_provider
                # finally). None (no usage reported) counts the run but invents no
                # field, so a non-Anthropic engine stays honestly UNKNOWN.
                if USAGE_SINK is not None:
                    try:
                        if not context_recorded:
                            # J2: the model's context window, from the provider
                            # (Ollama /api/show, Gemini models.get, or the
                            # documented model_facts table) — asked ONCE per task,
                            # here on the worker thread so the Qt thread never
                            # waits on it. None ⇒ the face says "context window
                            # not reported by <provider>", never a guess.
                            context_recorded = True
                            window = getattr(self._provider, "context_window", None)
                            source = getattr(self._provider, "context_window_source", None)
                            USAGE_SINK.set_context_window(
                                window() if callable(window) else None,
                                source() if callable(source) else None)
                    except Exception:
                        pass

                ledger["stop_reason"] = stop_reason
                # Round 3: read once, for this reply, which calls arrived cut
                # ({tool_use id: {reason, chars}}). Only a dict counts: a
                # stand-in provider's attribute can be anything (a MagicMock).
                cut_by_id = getattr(self._provider, "last_cut", None)
                if not isinstance(cut_by_id, dict):
                    cut_by_id = {}
                if gate is not None and (self._abort or stop_reason == "tool_use"):
                    if gate.settle():
                        from synapse.panel.history_view import said_blocks as _said_blocks
                        content_blocks = _said_blocks(content_blocks, gate.shown)
                if self._abort:
                    return "stopped"

                if stop_reason == "tool_use" and last_round:
                    # The budget is spent: a call requested anyway is never run.
                    # Keep what the model said (as the token-limit branch below
                    # does, minus the unpaired call), close the turn in words, and
                    # record the close so the history ends on an assistant message.
                    kept = [block for block in content_blocks
                            if block.get("type") != "tool_use"]
                    narrated = _narration["this_turn"]
                    closing = _closing_line(narrated, cap)
                    _emit_token(("\n\n" if narrated else "") + closing)
                    from synapse.panel.history_view import ending_block as _ending_block
                    self._messages.append({
                        "role": "assistant",
                        "content": kept + [_ending_block(
                            closing, watch.left_nodes() if watch is not None else ())],
                    })
                    ledger["wrap_up"] = "closed"
                    logger.warning(
                        "Turn capped by %s after %d of %d rounds and %d tool calls; "
                        "the last round still asked for a tool, which was not run",
                        cap, iteration + 1, _MAX_TOOL_ITERATIONS, tool_calls_total)
                    return "cap_hit"

                if stop_reason == "tool_use":
                    calls = [block for block in content_blocks if block.get("type") == "tool_use"]

                    def _cut_of(block):
                        entry = cut_by_id.get(block.get("id"))
                        return entry if isinstance(entry, dict) else None

                    whole = [index for index, block in enumerate(calls) if _cut_of(block) is None]
                    if calls and not whole:
                        cut_rounds += 1
                        cut_reasons.extend(str(_cut_of(block).get("reason")) for block in calls)
                    else:
                        cut_rounds, cut_reasons = 0, []
                    if cut_rounds >= cut_rounds_stop:
                        # Round 3: every call of the last rounds arrived cut, so
                        # nothing has run. End as the no-progress stop does: the
                        # calls are not run, what the model said is kept, and the
                        # turn ends on words.
                        kept = [block for block in content_blocks
                                if block.get("type") != "tool_use"]
                        from synapse.panel.progress_watch import cut_closing_text
                        closing = cut_closing_text(cut_rounds, cut_reasons)
                        _emit_token(("\n\n" if _narration["this_turn"] else "") + closing)
                        from synapse.panel.history_view import ending_block as _ending_block
                        self._messages.append({
                            "role": "assistant",
                            "content": kept + [_ending_block(
                                closing, watch.left_nodes() if watch is not None else ())],
                        })
                        ledger["cut_calls"] = ledger.get("cut_calls", 0) + len(calls)
                        ledger["no_progress"] = {"reason": "cut", "rounds": cut_rounds}
                        logger.warning(
                            "Turn ended after %d rounds in a row of cut tool calls "
                            "(round %d, %d tool calls run)",
                            cut_rounds, iteration + 1, tool_calls_total)
                        return "no_progress"
                    # Cut calls never reach the watch: a cut call's stand-in input
                    # ({}) must not count as a repeat of an earlier real call.
                    stuck = (watch.check([calls[index] for index in whole])
                             if watch is not None else None)
                    # The watch numbers its replies by position among the calls it
                    # saw; dispatch numbers every call.
                    nudges = ({whole[index]: text for index, text in watch.nudges.items()}
                              if watch is not None else {})
                    if stuck is not None:
                        # As the cap close: the asked-for call is not run, what
                        # the model said is kept, and the turn ends on words.
                        kept = [block for block in content_blocks
                                if block.get("type") != "tool_use"]
                        closing = watch.closing_text(stuck)
                        _emit_token(("\n\n" if _narration["this_turn"] else "") + closing)
                        from synapse.panel.history_view import ending_block as _ending_block
                        self._messages.append({
                            "role": "assistant",
                            "content": kept + [_ending_block(closing, watch.left_nodes())],
                        })
                        ledger["no_progress"] = {key: stuck[key] for key in
                                                 ("reason", "rounds", "call", "times", "nudged")
                                                 if key in stuck}
                        logger.warning(
                            "Turn ended without progress after %d rounds and %d tool calls: %s",
                            iteration + 1, tool_calls_total, ledger["no_progress"])
                        return "no_progress"
                    # Append the assistant message with all content blocks
                    self._messages.append({
                        "role": "assistant",
                        "content": content_blocks,
                    })

                    # Process every tool_use block, collect results
                    tool_results: list[dict] = []
                    recipe_end = None   # the receipt of a recipe that ends the turn
                    try:
                        for index, block in enumerate(calls):
                            if self._abort:
                                tool_results.append({
                                    "type": "tool_result", "tool_use_id": block.get("id", ""),
                                    "content": "Cancelled before execution because the artist stopped this task.",
                                    "is_error": True,
                                })
                                ledger["tools"].append(
                                    {"name": block.get("name"), "is_error": True,
                                     "misses": None})
                                continue

                            cut = _cut_of(block)
                            if cut is not None:
                                # Round 3: a call the model did not finish (its reply hit
                                # the length limit, or its arguments are not JSON) is not
                                # run with whatever arrived. The model is told, and the
                                # turn goes on so it can send the call whole.
                                tool_results.append({
                                    "type": "tool_result", "tool_use_id": block.get("id", ""),
                                    "content": cut_call_text(block.get("name"), cut),
                                    "is_error": True,
                                })
                                ledger["cut_calls"] = ledger.get("cut_calls", 0) + 1
                                ledger["tools"].append(
                                    {"name": block.get("name"), "is_error": True,
                                     "misses": None, "cut": cut.get("reason")})
                                continue

                            nudge = nudges.get(index)
                            if nudge is not None:
                                # L4: a repeat of a read that already answered is
                                # not run; the model is told so, with that answer.
                                tool_results.append({
                                    "type": "tool_result", "tool_use_id": block.get("id", ""),
                                    "content": nudge, "is_error": False,
                                })
                                ledger["repeat_replies"] = ledger.get("repeat_replies", 0) + 1
                                watch.record_nudge(block)
                                continue

                            tool_t0 = _perf() if _perf is not None else None
                            # TT-8: reset first, so a count can only come from THIS call.
                            self._last_tool_misses = None
                            self._last_tool_noop = None
                            self._last_tool_changed = None
                            try:
                                result_msg = self._execute_tool_block(block)
                            except BaseException:
                                ledger["tools"].append(
                                    {"name": block.get("name"), "is_error": True,
                                     "misses": None})
                                # The dispatch boundary cannot infer whether a
                                # failed call already changed Houdini. Keep prior
                                # results and pair every remaining call truthfully.
                                tool_results.append({
                                    "type": "tool_result", "tool_use_id": block.get("id", ""),
                                    "content": "Execution outcome unknown: no tool result was received. Inspect the scene before retrying.",
                                    "is_error": True,
                                })
                                tool_results.extend({
                                    "type": "tool_result", "tool_use_id": pending.get("id", ""),
                                    "content": "Not executed because an earlier tool call ended the task with an error.",
                                    "is_error": True,
                                } for pending in calls[index + 1:])
                                raise
                            finally:
                                ledger["tool_ms"].append({
                                    "name": block.get("name"),
                                    "ms": round((_perf() - tool_t0) * 1000., 3)
                                    if tool_t0 is not None else None,
                                })
                            tool_results.append(result_msg)
                            tool_calls_total += 1
                            ledger["tool_calls_total"] = tool_calls_total
                            _is_error = (bool(result_msg.get("is_error"))
                                         if isinstance(result_msg, dict) else None)
                            from synapse.panel.tool_gateway import ledger_name as _ledger_name
                            ledger["tools"].append({
                                # A gateway call is recorded under the tool it ran.
                                "name": _ledger_name(self, block),
                                "is_error": _is_error,
                                # TT-8: a warn result stays is_error False; its
                                # miss count is what tells it apart from a clean one.
                                "misses": (None if _is_error is not False
                                           else getattr(self, "_last_tool_misses", None)),
                            })
                            if watch is not None:
                                watch.record(block, _is_error,
                                             getattr(self, "_last_tool_misses", None),
                                             getattr(self, "_last_tool_noop", None),
                                             getattr(self, "_last_tool_changed", None),
                                             result=(result_msg.get("content")
                                                     if isinstance(result_msg, dict) else None))
                            if getattr(self, "_held_call", None):
                                from synapse.panel import decision_hold as _hold
                                self._held_call["more"] = len(calls) - index - 1
                                recipe_end = {"text": _hold.HELD, "outcome": "held"}
                                tool_results.extend({
                                    "type": "tool_result", "tool_use_id": pending.get("id", ""),
                                    "content": _hold.NOT_RUN, "is_error": True,
                                } for pending in calls[index + 1:])
                                break
                            if getattr(self, "_astray_stop", None):
                                # The same edit to the wrong node again: end here.
                                recipe_end = {"text": self._astray_stop, "outcome": "held"}
                                tool_results.extend({
                                    "type": "tool_result", "tool_use_id": pending.get("id", ""),
                                    "content": "Not run: the task ended before this call.", "is_error": True,
                                } for pending in calls[index + 1:])
                                break
                            if recipe_watch is not None:
                                recipe_end = recipe_watch.recipe_ending(
                                    block, result_msg, calls[index + 1:])
                            if recipe_end is not None:
                                from synapse.scene_recipes.panel_turn import NOT_RUN as _not_run
                                tool_results.extend({
                                    "type": "tool_result", "tool_use_id": pending.get("id", ""),
                                    "content": _not_run, "is_error": True,
                                } for pending in calls[index + 1:])
                                break
                    finally:
                        # Also commit earlier results when a later dispatch raises.
                        if tool_results:
                            # 9/30: bound every result before it enters history (one 24 MB result made each
                            # later request exceed the model service's payload limit, HTTP 413).
                            from synapse.core.tool_results import cap_tool_results
                            from synapse.panel.model_reply import shape_tool_results
                            self._messages.append({
                                "role": "user",
                                "content": cap_tool_results(shape_tool_results(tool_results, calls=calls)),
                            })
                    # A stop during the build: the artist gets no receipt.
                    if recipe_end is not None and self._abort and recipe_end["outcome"] != "held":
                        return "stopped"
                    if recipe_end is not None:
                        # 5.106: SYNAPSE built it and read it back. The receipt is
                        # the closing message; the model adds nothing after it.
                        _own_layer = getattr(self, "_own_layer", None)
                        if recipe_end["outcome"] in ("built", "partial") and callable(_own_layer):
                            from synapse.scene_recipes.panel_turn import with_shot as _with_layer
                            recipe_end["text"] = _with_layer(recipe_end["text"], _own_layer(recipe_end.get("made") or (), True))
                        _shot_after = getattr(self, "_shot_after", None)
                        if recipe_end["outcome"] != "held" and callable(_shot_after):
                            from synapse.scene_recipes.panel_turn import with_shot as _with_shot
                            _shot = _shot_after(recipe_watch, unread=False)
                            recipe_end["text"] = _with_shot(recipe_end["text"], _shot)
                            ledger["shot_facts"] = bool(_shot)
                        _emit_token(("\n\n" if _narration["this_turn"] else "") + recipe_end["text"])
                        from synapse.panel.history_view import receipt_block as _receipt_block
                        self._messages.append({
                            "role": "assistant",
                            "content": [_receipt_block(recipe_end["text"], recipe_end["outcome"])],
                        })
                        ledger["recipe_outcome"] = recipe_end["outcome"]
                        return "completed"
                    if watch is not None:
                        watch.end_round(len(whole))   # cut calls did not run

                else:
                    # end_turn, max_tokens, or anything else -- we're done.
                    # The panel syncs this history at completion. Keep the answer
                    # the artist saw so the next request can refer back to it.
                    # A token limit can leave an incomplete tool_use block. It was
                    # not executed, so do not replay an unpaired call next time.
                    completed = [block for block in content_blocks
                                 if block.get("type") != "tool_use"]
                    verdict = gate.finish(not last_round, " ".join(
                        str(b.get("text") or "") for b in completed
                        if b.get("type") == "text")) if gate is not None else "show"
                    if verdict == "again":
                        # The reply claimed work no call did. It is neither shown
                        # nor kept; the next round carries gate.note.
                        ledger["truth_retries"] = gate.retries
                        self.activity_changed.emit("Checking the reply against the scene…")
                        continue
                    if verdict == "replace":
                        closing, left = gate.replacement()
                        _emit_token(("\n\n" if _narration["this_turn"] else "") + closing)
                        from synapse.panel.history_view import ending_block as _ending_block
                        kept = [{"type": "text", "text": gate.shown}] if gate.shown.strip() else []
                        self._messages.append({
                            "role": "assistant", "content": kept + [_ending_block(closing, left)]})
                        ledger["reply_withheld"] = True
                        if last_round:
                            ledger["wrap_up"] = "answered"
                            return "cap_hit"
                        return "completed"
                    if completed:
                        self._messages.append({
                            "role": "assistant",
                            "content": completed,
                        })
                    # 10/1: a token-limit stop with nothing shown used to end
                    # silently as "completed" (hidden reasoning can spend the
                    # whole budget). Say so on the panel and keep the ledger honest.
                    if stop_reason in ("length", "max_tokens") and not any(
                            block.get("type") == "text" and str(block.get("text") or "").strip()
                            for block in completed):
                        logger.warning(
                            "Model hit its response token limit (stop_reason=%s) "
                            "before answering or completing a tool call", stop_reason)
                        closing = (getattr(self, "_window_warning", None)
                                   or "I ran out of response budget before answering -- "
                                      "please send that again.")
                        _emit_token(closing)
                        from synapse.panel.history_view import keep_line as _keep_line
                        _keep_line(self._messages, closing)
                        return "truncated"
                    # PUX-05: text was shown ("Building the network now...") but the
                    # tool call after it was cut off and dropped above. Ending as
                    # "completed" told the artist nothing; nothing ran in Houdini.
                    if stop_reason in ("length", "max_tokens") and len(completed) < len(content_blocks):
                        cut = [str(block.get("name") or "a tool call") for block in content_blocks
                               if block.get("type") == "tool_use"]
                        logger.warning(
                            "Model hit its response token limit (stop_reason=%s) "
                            "mid tool call; dropped unexecuted: %s", stop_reason, ", ".join(cut))
                        from synapse.panel.history_view import CUT_PREFIX as _cut_prefix, keep_ending as _keep_ending
                        closing = (_cut_prefix + "%s call before it ran, so "
                                   "that call changed nothing in Houdini. Please send that again, or ask "
                                   "for a smaller step." % ", ".join(cut))
                        _emit_token("\n\n" + closing)
                        _keep_ending(self._messages, closing, bool(completed))
                        return "truncated"
                    # Claimed-action check: a final answer that says it deleted,
                    # created or wired nodes when no successful call did.
                    # Then menu entries, starting brightness, what nobody looked at,
                    # who renders, and typed values the scene does not have. Each line is
                    # stored with the reply, so a chat that is opened again does not show a
                    # flagged reply as a clean one.
                    from synapse.panel.history_view import keep_line as _keep_line
                    # The typed values are read first and shown last: where a value has
                    # its own line, the lines before it don't say the same miss again.
                    def _ask(name, *given):
                        check = getattr(self, name, None)
                        return check(*given) if callable(check) else None
                    _told = []
                    _values = _ask("_say_not_set", _told)
                    _other = _ask("_say_other_node")
                    for _line in (_ask("_check_claimed_actions", completed, ledger, _told),
                                  _ask("_check_claimed_entries", completed, _told),
                                  _ask("_starting_brightness", completed),
                                  _ask("_say_camera_stayed"),
                                  _other,
                                  _ask("_say_what_was_read", completed),
                                  _ask("_say_not_looked", completed, _told, "Check:" in (_other or "")),
                                  _ask("_say_no_render", completed),
                                  _values):
                        if _line:
                            _emit_token(_line)
                            _keep_line(self._messages, _line)
                    # L9: record the sequential-turn count (the dominant latency
                    # term) so an imperative build (many turns) vs a one-shot
                    # declarative call (1 turn) is measurable on disk.
                    logger.info(
                        "Conversation complete: %d turns, %d tool calls",
                        iteration + 1, tool_calls_total,
                    )
                    if last_round:
                        # It answered, but only because the budget ran out: the
                        # cap stays visible in the ledger.
                        ledger["wrap_up"] = "answered"
                        return "cap_hit"
                    return "completed"

            logger.warning(
                "Hit max tool-use iterations (%d) with %d tool calls, stopping -- "
                "likely an imperative build that should have been one declarative "
                "synapse_solaris_build_graph call",
                _MAX_TOOL_ITERATIONS, tool_calls_total,
            )
            return "cap_hit"

        try:
            ledger["outcome"] = _run_turns()
            _tell_the_camera = getattr(self, "_tell_the_camera", None)
            if callable(_tell_the_camera):
                _tell_the_camera(_emit_token)
            _own_layer = getattr(self, "_own_layer", None)
            if callable(_own_layer):
                _own_layer()
            # Not after a stop: the artist ended the task, and a call may still
            # be finishing.
            _receipt = None
            if (recipe_watch is not None and not self._abort
                    and "recipe_outcome" not in ledger):
                _receipt = recipe_watch.closing()
                if self._abort:                     # stopped during the read
                    _receipt = None
            _shot_after = getattr(self, "_shot_after", None)
            _shot = _shot_after(recipe_watch) if callable(_shot_after) and "shot_facts" not in ledger else None
            if self._abort:                         # the same
                _shot = None
            if _receipt:
                from synapse.scene_recipes.panel_turn import with_shot as _with_shot
                _receipt = _with_shot(_receipt, _shot)
                _say_it_changed = getattr(self, "_say_it_changed", None)
                if callable(_say_it_changed):       # above the list that shows it
                    _say_it_changed(recipe_watch, _emit_token)
                _emit_token("\n\n" + _receipt)
                ledger["scene_receipt"] = True
                from synapse.panel.history_view import keep_turn_receipt
                keep_turn_receipt(self._messages, _receipt)
            elif _shot:
                _emit_token("\n\n" + _shot)
                from synapse.panel.history_view import keep_line as _keep_line
                _keep_line(self._messages, _shot)
            if _shot:
                ledger["shot_facts"] = True
            _look_after = getattr(self, "_look_after", None)
            _seen = _look_after(getattr(recipe_watch, "changes", ())) if callable(_look_after) else None
            if _seen and not getattr(recipe_watch, "left", False):     # of another scene's view
                _emit_token("\n\n" + _seen)
                from synapse.panel.history_view import keep_line as _keep_line
                _keep_line(self._messages, _seen)
                ledger["sight"] = True
        except Exception:
            _tell_the_camera = getattr(self, "_tell_the_camera", None)
            if callable(_tell_the_camera):
                _tell_the_camera(_emit_token)
            raise
        finally:
            sight = getattr(self, "_sight", None)
            if sight is not None:
                sight.closing(cancelled=True)   # a turn that failed: does nothing after the one above
            try:
                row = dict(ledger)
                # The turn's self-check record, read from the ledger as it
                # ends (panel/turn_check.py). Never raises; None if absent.
                _turn_check = getattr(self, "_record_turn_check", None)
                row["turn_check"] = _turn_check(ledger) if callable(_turn_check) else None
                row["worker_ms"] =(round((_perf() - _worker_t0) * 1000., 3)
                                    if _worker_t0 is not None else None)
                shadow = getattr(self, "_shadow_job", None)
                row["jev"] = shadow.snapshot() if shadow is not None else None
                row["ts"] = time.time()
                usage = None
                if USAGE_SINK is not None:
                    snap = USAGE_SINK.snapshot()
                    if snap:
                        # Task fields only; None stays None (UNKNOWN, never 0).
                        usage = {k: snap.get(k) for k in (
                            "input_tokens", "output_tokens",
                            "cache_read", "cache_creation", "runs")}
                row["usage"] = usage
                path = _usage_ledger_path()
                os.makedirs(os.path.dirname(path), exist_ok=True)
                from synapse.core.file_lock import append
                append(path, json.dumps(row, default=str) + "\n")
            except Exception:
                pass  # the ledger never reaches the artist


    def _describe_request(self) -> None:
        """The request's facts for the change log: its words, the model, and whether that model
        runs on this computer. "" when not known. Never raises."""
        scope = getattr(self, "_request_scope", None)
        try:
            scope.words = self._asked()
            scope.model = getattr(self._provider, "model_identity", "") or ""
            from urllib.parse import urlsplit

            from synapse.model_access import is_loopback_host
            from synapse.panel.connections import provider_spec
            host = urlsplit(provider_spec(self._provider).endpoint).hostname
            # Ollama relays its cloud models through this computer's own address.
            relayed = self._provider.id == "ollama" and scope.model.lower().endswith((":cloud", "-cloud"))
            if host:
                scope.by = "cloud" if relayed or not is_loopback_host(host) else "local"
        except Exception:  # noqa: BLE001 -- an unknown stays ""
            logger.debug("the request's model was not described", exc_info=True)

    # ------------------------------------------------------------------
    # Single tool execution
    # ------------------------------------------------------------------

    def _execute_tool_block(self, block: dict) -> dict:
        """Execute one tool_use block, preferring MCP dispatch.

        Tries the local MCP endpoint first (worker-thread safe, gets
        resilience + journal logging). Falls back to Qt signal-based
        main-thread dispatch if MCP is unavailable.

        Returns a tool_result content block for the next API call.
        """
        # Tool gateway (tool_gateway.py): synapse_find_tool / synapse_call_tool.
        # A call re-enters this method with the inner tool's name, so every
        # check below applies to it. None for every other tool.
        from .tool_gateway import intercept as _gateway_intercept
        gateway_result = _gateway_intercept(self, block)
        if gateway_result is not None:
            return gateway_result
        tool_use_id = block["id"]
        tool_name = block["name"]
        tool_input = block.get("input", {})

        # Another scene is open: this request is over, also with its panel closed.
        from synapse.core import scene_tie
        if scene_tie.is_cut(self):
            self._abort = True
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps({"error": scene_tie.REFUSED, "outcome": "refused",
                                           "dispatched": "no", "reason": "another_scene"}, sort_keys=True)}

        # Exposure is unavailable across profiles, including interactive calls.
        # The gateway re-enters here with its parsed inner arguments.
        from synapse.panel import decision_hold, exposure_hold
        if tool_name == exposure_hold.PLACE_LIGHT:
            tool_input, left_out = exposure_hold.for_a_new_light(self, tool_input)
            if left_out is not None:
                return exposure_hold.say_left_out(self, self._execute_tool_block({**block, "input": tool_input}), left_out)
        # "Move shot_cam 2 units to the left" goes left, and 2 units.
        from synapse.panel import camera_direction
        other_way = camera_direction.wrong(self, tool_name, tool_input)
        if other_way:
            self.tool_status.emit(tool_name, "error", "That was another way than you asked for, so it wasn't done.")
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps(camera_direction.refused(other_way), sort_keys=True)}
        # "70mm on shot_cam" changes the lens, and no camera that was there moves for it.
        from synapse.panel import lens_hold
        sent, held = lens_hold.fit(self, tool_name, tool_input)
        if held and sent is None:
            self.tool_status.emit(tool_name, "error", "You asked for %s, so the camera wasn't moved." % ("the lens" if self._lens_line else "something else"))
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps(lens_hold.refused(self, held), sort_keys=True)}
        if held:
            tool_input.clear()                  # the record of this turn says what was sent, not what the model tried
            tool_input.update(sent)
            return lens_hold.say_held(self, self._execute_tool_block(block), held)
        if getattr(self, "_camera_perhaps", None):
            return lens_hold.goes(self, block)
        # "Another camera on the vase" makes one: the camera that was there isn't turned for it.
        from synapse.panel import new_camera_hold
        sent, kept = new_camera_hold.fit(self, tool_name, tool_input)
        if kept and sent is None:
            self.tool_status.emit(tool_name, "error", "You asked for a new camera, so the old one wasn't changed.")
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps(new_camera_hold.refused(kept), sort_keys=True)}
        if kept:
            tool_input.clear()                  # as above: the record says what was sent
            tool_input.update(sent)
            return new_camera_hold.say_kept(self._execute_tool_block(block), kept)
        # "On the rim of the vase" is about its rim, also when the model sends the vase.
        from synapse.panel import camera_part
        if tool_name == camera_part.TOOL and not getattr(self, "_camera_part_read", False):
            named, self._camera_part_read = camera_part.fit(self, tool_name, tool_input), True
            try:
                return camera_part.say(self, tool_input, named, self._execute_tool_block(block))
            finally:
                self._camera_part_read = False
        # A decided value was stated when it was decided, so going back to it is no guess.
        if not decision_hold.brings_back(tool_name, tool_input, getattr(self, "_order_typed", "")) and (
                exposure_hold.blocks(self, tool_name, tool_input)):
            self.tool_status.emit(tool_name, "error", exposure_hold.refusal(self))
            return {"type": "tool_result", "tool_use_id": tool_use_id,
                    "is_error": True, "content": json.dumps({
                        "error": exposure_hold.refusal(self), "outcome": "refused",
                        "dispatched": "no", "reason": exposure_hold.reason(self)},
                        sort_keys=True)}

        # A refusal must not prompt an alternate mutation in the same turn.
        from synapse.core.manual_history import STOP as history_stop, includes_history, refusal_result
        if includes_history(tool_name, tool_input):
            self._history_held = True
        history_held = getattr(self, "_history_held", False) is True
        policy_reason = None

        # --- Allowlist gate (load-bearing security check) ---
        # The autonomous worker has no human in the loop. Deny anything outside
        # the worker policy BEFORE dispatch. enforce_worker_policy=False
        # preserves the interactive/human-in-the-loop path untouched.
        if self._enforce_worker_policy:
            allowed, reason = is_tool_allowed_for_worker(
                tool_name, request_scope=getattr(self, "_request_scope", None),
                tool_input=tool_input)
            if not allowed:
                if not history_held:
                    self.tool_status.emit(tool_name, "error", translate_tool_error(tool_name, reason))
                    return denial_tool_result(tool_use_id, tool_name, reason)
                # Preserve the policy refusal without inviting another route.
                policy_reason = reason

        if history_held:
            self.tool_status.emit(tool_name, "error", history_stop)
            return refusal_result(tool_use_id, policy_reason)

        # The gateway re-enters here with the actual inner tool. Preserve the
        # existing policy, then stop a repeat before either transport can run.
        from synapse.panel import move_recovery
        guard = getattr(self, "_move_guard", None)
        move_path = move_recovery.address(tool_name, tool_input) if guard else None
        if guard and guard.stop(tool_name, tool_input, move_path):
            self.tool_status.emit(tool_name, "error", move_recovery.STOP)
            return {"type": "tool_result", "tool_use_id": tool_use_id,
                    "is_error": True, "content": json.dumps({
                        "error": move_recovery.STOP, "outcome": "retry_blocked",
                        "dispatched": "no", "reason": "unconfirmed_solaris_translation"},
                        sort_keys=True)}

        # Small window: ask for the compact inspect (defaults left out), one
        # scene level, and the compact knowledge lookup (matching parms only).
        if (tool_name in ("synapse_inspect_node", "synapse_inspect_scene", "synapse_knowledge_lookup")
                and isinstance(tool_input, dict)
                and getattr(self, "_compact_inspect", False)
                and "compact" not in tool_input):
            tool_input = dict(tool_input, compact=True)

        # "How many points does it have": the read counts them, cooking first when that is quick and safe.
        if tool_name == "synapse_inspect_node" and isinstance(tool_input, dict):
            from synapse.panel import number_words
            tool_input = {k: v for k, v in tool_input.items() if k != "cook_for_answer"}
            if number_words.asks(self._asked()):
                tool_input.update(include_geometry=True, cook_for_answer=True)

        # A question changes nothing, whatever the model makes of it (read_first).
        from synapse.panel import read_first
        if read_first.refuses(self, tool_name, tool_input):
            self.tool_status.emit(tool_name, "error", "You asked a question, so nothing was changed.")
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps({"error": read_first.REFUSED, "outcome": "refused", "dispatched": "no",
                                           "reason": read_first.REASON}, sort_keys=True)}

        # The request names one node and this edit is for another like it (named_node).
        from synapse.panel import named_node
        astray = named_node.stray(self._asked(), tool_name, tool_input, self._made()) if _may_mutate(tool_name) else None
        if astray is not None:
            again = (tool_name, json.dumps(tool_input, sort_keys=True, default=str))
            sent, round_ = self.__dict__.setdefault("_astray", {}), len(self._messages)
            if sent.setdefault(again, round_) != round_:        # it was told, and sent it again
                self._astray_stop = named_node.stopped(astray, getattr(self, "_changed_nodes", None))
            self._last_astray = astray
            said = named_node.refusal(astray)
            self.tool_status.emit(tool_name, "error", "Stopped an edit to %s: you named %s." % (
                astray["node"], astray["named"]))
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps({"error": said, "outcome": "refused", "dispatched": "no",
                                           "reason": named_node.REASON}, sort_keys=True)}

        # A request for one thing gets one thing (one_thing): no whole rig for a rim light.
        from synapse.panel import one_thing
        beyond = one_thing.too_much(self._asked(), tool_name, tool_input) if _may_mutate(tool_name) else None
        if beyond is not None:
            self.tool_status.emit(tool_name, "error", one_thing.status(beyond))
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps({"error": one_thing.refusal(beyond), "outcome": "refused",
                                           "dispatched": "no", "reason": one_thing.REASON}, sort_keys=True)}

        # --- F2 retry circuit-breaker ---
        cmd_key = (tool_name, json.dumps(tool_input, sort_keys=True, default=str))
        breaker_msg = self._check_retry_breaker(cmd_key)
        if breaker_msg is not None:
            self.tool_status.emit(tool_name, "error", breaker_msg)
            return {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": breaker_msg,
                "is_error": True,
            }

        # One lost reply is enough for a call that would add something twice.
        if cmd_key in getattr(self, "_may_have_run", ()):
            self.tool_status.emit(tool_name, "error", _NOT_SENT_AGAIN)
            return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                    "content": json.dumps({"error": _NOT_SENT_AGAIN, "outcome": "unknown_outcome",
                                           "dispatched": "no"}, sort_keys=True)}

        summary = json.dumps(tool_input, default=str)[:120] if tool_input else ""
        self.tool_status.emit(tool_name, "running", summary)

        # Track tool call for session integrity (best-effort)
        try:
            from synapse.panel.session_integrity import get_tracker
            get_tracker().record_tool_call(tool_name, tool_input)
        except Exception:
            pass

        # The call carries this request's record token to the handler (the
        # delete/unlock checks and the change log, core/request_scope.py); tool_input itself, used
        # for logs and retry keys, never holds it.
        from synapse.core.request_scope import dispatch_input
        if tool_name == "houdini_set_parm" and getattr(self, "_request_scope", None) is not None:
            from synapse.panel import link_words, view_words
            self._request_scope.links_may_go = link_words.may_go(self._asked(), self._replied_before())
            self._request_scope.view_may_move = view_words.may_move(self._asked())
        if tool_name in ("synapse_solaris_build_graph", "houdini_create_node") and (
                getattr(self, "_request_scope", None) is not None):
            self._request_scope.asked_for = one_thing.one(self._asked())
            self._request_scope.any_place = one_thing.names_no_place(self._asked())
            if not hasattr(self._request_scope, "said_object_level"):       # once a request: the first refusal ends it
                self._request_scope.said_object_level = one_thing.says_object_level(self._asked())
                self._request_scope.stage_first = not self._request_scope.said_object_level
        dispatch_args = dispatch_input(tool_name, tool_input,
                                       getattr(self, "_request_scope", None))

        # A change that goes against a saved decision waits for the artist's yes
        # (decision_hold). The turn ends; the panel asks and runs this very call.
        # The interactive path and headless runs have nobody to ask.
        if tool_name == "synapse_decide":
            named = decision_hold.targets(
                tool_input.get("decision"), getattr(self, "_turn_edits", None) or getattr(self, "_earlier_edits", None) or [])
            dispatch_args = {k: v for k, v in dispatch_args.items() if k != "targets"}
            if named:
                dispatch_args["targets"] = named
        elif tool_name == "synapse_light_by_role":
            from synapse.panel.claim_check import _is_typed_message, _message_text
            from synapse.prompts import light_rule
            dispatch_args = light_rule.checked(
                dispatch_args, [_message_text(m) for m in self._messages if _is_typed_message(m)])
        if tool_name != "synapse_decide" and getattr(self, "_asks_before_undoing", False) is True and _may_mutate(tool_name):
            found = decision_hold.conflicts(tool_name, tool_input, line=getattr(self, "_order_typed", ""),
                                            asked=getattr(self, "_notes_asked", ()), worker=self)
            if found:
                self._held_call = {"tool": tool_name, "input": dict(tool_input), "found": found}
                self.tool_status.emit(tool_name, "held", decision_hold.HELD)
                return {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": True,
                        "content": json.dumps({"error": decision_hold.HELD, "outcome": "held",
                                               "dispatched": "no"}, sort_keys=True)}

        turn_watch = self._turn_watch() if _may_mutate(tool_name) else None
        if turn_watch is not None:
            turn_watch.before(tool_name, tool_input)
        if _may_mutate(tool_name):
            self._look_before()

        # --- Try MCP dispatch first (worker-thread safe) ---
        try:
            mcp_result = try_mcp_tool_call(tool_name, dispatch_args)
            if mcp_result is not None:
                try:
                    mcp_result, is_error = unpack_tool_result(mcp_result)
                except RuntimeError as exc:
                    # A malformed response is a decoding failure after dispatch.
                    # Keep it on the unreadable-result path below. A RuntimeError
                    # from try_mcp_tool_call itself still carries the tool error.
                    raise ValueError("Unreadable MCP response") from exc
                if is_error:
                    if guard:
                        guard.observe_error(move_path, mcp_result)
                    # BP9-WORKER: the artist sees WHY, not the input echo.
                    err_text = (mcp_result if isinstance(mcp_result, str)
                                else json.dumps(mcp_result, sort_keys=True, default=str))
                    self.tool_status.emit(
                        tool_name, "error",
                        translate_tool_error(tool_name, err_text)[:120])
                    self._note_may_have_run(cmd_key, err_text)
                    return {
                        "type": "tool_result", "tool_use_id": tool_use_id,
                        "content": (mcp_result if isinstance(mcp_result, str)
                                    else json.dumps(mcp_result, sort_keys=True, default=str)),
                        "is_error": True,
                    }
                self._retry_abandons.pop(cmd_key, None)  # F2: success clears
                # Extract integrity block if present in result
                self._track_integrity(mcp_result)
                # RETINA T0: run the render's file-truth receipt off the Qt
                # thread (this IS the worker thread — correct place for the
                # manifest + EXR-header file I/O).
                self._emit_render_receipt(tool_name, mcp_result)
                misses = result_misses(mcp_result)
                self._last_tool_misses = len(misses)
                # L4: a write that landed and changed nothing (server/stage_noop.py).
                self._last_tool_noop = bool(isinstance(mcp_result, dict)
                                            and (mcp_result.get("noop_warning") or mcp_result.get("unchanged")))
                self._last_tool_changed = _scene_changed(mcp_result)
                self._emit_landed(tool_name, summary, mcp_result, misses)
                self._note_request_effects(tool_name, tool_input, mcp_result)
                content_str = _result_content(mcp_result, misses)
                result = {
                    "type": "tool_result",
                    "tool_use_id": tool_use_id,
                    "content": content_str,
                    "is_error": False,
                }
                # THE LAST LINK. _handle_capture_viewport has always worked -
                # it reads the GL framebuffer correctly via the flipbook API and
                # writes a file. And the file went nowhere: this module
                # contained ZERO occurrences of "image" or "base64". SYNAPSE
                # could take the picture and had never shown one to a model.
                #
                # Anthropic accepts a LIST of content blocks inside a
                # tool_result, images included, so the whole gap was: notice the
                # path, read the bytes, attach the block.
                #
                # Returns `result` unchanged when the model cannot see, when the
                # file is missing or oversized, or when the tool returned no
                # path - and says WHY in the text the model reads, because a
                # silent failure here is indistinguishable from a model that
                # looked and saw nothing.
                try:
                    from .vision_attach import attach_image
                    # model_identity is the provider's own name for the engine
                    # (providers/base.py:34). Asking the PROVIDER rather than
                    # holding a copy means the multi-provider switch cannot
                    # leave this stale - the model that answers is the model
                    # whose capability was checked.
                    _model = getattr(self._provider, "model_identity", "") or ""
                    result, _verdict = attach_image(result, mcp_result, _model,
                                                    checked_vision=self._checked_vision())
                    # THE VERDICT GOES TO THE PANEL, not just to the model.
                    #
                    # v1 put the refusal in the tool result and trusted the
                    # model to relay it. Measured on a live turn: glm-5:cloud
                    # received "not vision-capable, the capture was NOT sent",
                    # absorbed it, and answered "here's what I can see from the
                    # viewport capture" - fluent, plausible, entirely inferred
                    # from the node graph, and indistinguishable from sight.
                    #
                    # A note in a tool result is a REQUEST. This is the flag,
                    # and it rides the same rail as every other tool status, so
                    # it reaches the result surface where the model cannot
                    # author it away.
                    if _verdict is not None:
                        self.tool_status.emit("vision", _verdict[0], _verdict[1])
                except Exception:
                    pass
                return result
        except RuntimeError as exc:
            if guard:
                guard.observe_error(move_path, exc)
            # MCP returned a JSON-RPC error — tool-level failure. A call that
            # may STILL be running inside Houdini is an ABANDON: it may have
            # started, so it counts toward the F2 retry circuit-breaker. Two
            # sources say so: the legacy text variant ("...may STILL be running
            # inside Houdini...") and, since BRAINSTEM-5, the typed one — an
            # unknown_outcome on a MUTATING tool, attached by the MCP client.
            if ("STILL be running inside Houdini" in str(exc)
                    or _counts_as_abandon(exc, tool_name)):
                self._note_abandon(cmd_key)
            self.tool_status.emit(
                tool_name, "error", translate_tool_error(tool_name, str(exc))[:120])
            # The exception can carry the write's machine-readable receipt
            # (tool_executor attaches it). Stringifying it here dropped the
            # evidence at the last hop before the model.
            detail = failure_detail(exc)
            self._note_may_have_run(cmd_key, detail)
            return {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": detail,
                "is_error": True,
            }
        except Exception:
            # Result decoding or observation can fail after execution, too.
            # Only the explicit None above proves local fallback is safe.
            self._note_abandon(cmd_key)
            _unreadable = ("The tool outcome could not be read. Do not retry; "
                           "check the scene/cook state first.")
            self.tool_status.emit(
                tool_name, "error", translate_tool_error(tool_name, _unreadable)[:120])
            content = _unreadable
            if _may_mutate(tool_name):
                unknown = {"outcome": "unknown_outcome"}
                if guard:
                    guard.observe_error(move_path, unknown)
                content = failure_detail(unknown, _unreadable)
            self._note_may_have_run(cmd_key, content)
            return {
                "type": "tool_result", "tool_use_id": tool_use_id,
                "content": content,
                "is_error": True,
            }

        # --- Fallback: dispatch on a daemon thread (off-main) ---
        # The MCP path is down (try_mcp_tool_call returned None above), so the
        # hwebserver thread is not going to run the handler for us. The OLD
        # fallback emitted a Qt signal delivered via AutoConnection to
        # ToolExecutor.execute_tool on the MAIN thread — which meant the entire
        # handler (including node.render / execute_python / solaris_build_graph)
        # ran UNINTERRUPTIBLY on the GUI thread: every internal run_on_main call
        # hit Fast path 2 (main_thread.py:240, "caller IS main thread → fn()
        # inline, NO timeout possible"). That is the multi-second "cannot
        # select nodes" freeze the artist feels while chatting.
        #
        # Instead, run the SAME dispatch on a daemon thread. Because the daemon
        # thread is OFF main, handler.handle's internal run_on_main calls take
        # the DEFERRED path (hdefereval.executeDeferred + per-tool timeout,
        # interleaved with UI events) — identical to what the MCP path does
        # when the bridge is up. The main thread is freed for node selection /
        # viewport / the 1s FreezeChain heartbeat. The tool_requested signal +
        # execute_tool slot stay in place for any direct/test caller and as a
        # fallback-of-last-resort, but the worker no longer routes through
        # them.
        request = ToolRequest(
            tool_use_id=tool_use_id,
            tool_name=tool_name,
            tool_input=dispatch_args,
        )

        self._dispatch_off_main(request)

        # Block until executor completes (or per-tool timeout — C7)
        budget = _wait_budget(tool_name)
        completed = request.done.wait(timeout=budget)
        if not completed:
            self._note_abandon(cmd_key)  # F2: worker-level abandon
            request.error = (
                f"Tool {tool_name!r} did not finish within {budget:.0f}s — it may "
                "STILL be running inside Houdini. Do not retry; check the scene/"
                "cook state first."
            )

        # Determine status
        if request.error:
            failure = request.failure
            # The worker's budget may expire before a late write finishes.
            # Keep uncertainty for every possible edit. Only the translation
            # guard decides whether a particular path also needs a retry veto.
            from synapse.server.main_thread import MainThreadTimeout
            never_began = isinstance(failure, MainThreadTimeout) and failure.started is False
            timed_out = isinstance(failure, MainThreadTimeout) and not never_began
            if (not completed or timed_out) and _may_mutate(tool_name):
                failure = {"outcome": "unknown_outcome"}
            if guard:
                guard.observe_error(move_path, failure)
            self.tool_status.emit(
                tool_name, "error",
                translate_tool_error(tool_name, str(request.error))[:120])
            # ``request.failure`` is the handler payload (or exception) the
            # executor kept beside the message; a parm-write refusal's receipt
            # lives there. Without it the fallback returned a sentence only.
            content_str = failure_detail(failure, request.error)
            is_error = True
            if not never_began:
                self._note_may_have_run(cmd_key, content_str)
        else:
            misses = result_misses(request.result)
            self._last_tool_misses = len(misses)
            self._last_tool_noop = bool(isinstance(request.result, dict)
                                        and (request.result.get("noop_warning") or request.result.get("unchanged")))
            self._last_tool_changed = _scene_changed(request.result)
            self._emit_landed(tool_name, summary, request.result, misses)
            self._note_request_effects(tool_name, tool_input, request.result)
            self._retry_abandons.pop(cmd_key, None)  # F2: success clears
            if isinstance(request.result, dict):
                self._track_integrity(request.result)
                # RETINA T0 receipt on the fallback (Qt executor) path too.
                self._emit_render_receipt(tool_name, request.result)
                content_str = _result_content(request.result, misses)
            elif request.result is not None:
                content_str = str(request.result)
            else:
                content_str = "OK"
            is_error = False

        result = {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": content_str,
            "is_error": is_error,
        }
        # THE SAME ATTACH, ON THE OTHER BRANCH.
        #
        # _execute_tool_block has two paths - MCP first, then this Qt-signal
        # fallback - and the first version of this wired ONLY the MCP one. So
        # whether a viewport capture reached the model depended on which route
        # its tool happened to take, which is not a decision anyone made.
        #
        # Measured live: Fable 5, vision-capable, on a session that HAD the
        # code, answered "the capture tool gives me the image file, but it
        # doesn't stream the pixels back to me". It was right. The attach was
        # sitting on the branch its tool did not take.
        #
        # That is 'built and connected to nothing' with the connection half
        # made, which is harder to see than not making it at all.
        try:
            from .vision_attach import attach_image
            _model = getattr(self._provider, "model_identity", "") or ""
            result, _verdict = attach_image(result, request.result, _model,
                                            checked_vision=self._checked_vision())
            if _verdict is not None:
                self.tool_status.emit("vision", _verdict[0], _verdict[1])
        except Exception:
            pass
        return result

    # Here, not in unread_facts: that import can be what failed.
    _CLAIM_CHECK_FAILED = (
        "\n\nNot checked: the check that compares this reply with what SYNAPSE did "
        "could not run. Look at the network before relying on it.")

    def _truth_gate(self, emit):
        from synapse.panel.truth_gate import TruthGate
        return TruthGate(self, emit)

    def _check_claimed_actions(self, completed, ledger, told=()):
        """The note to show when the final text claims a delete, create or
        connect that no successful tool call in this request backs, says how the
        scene is when no tool was called, or cites saved records that no call opened,
        else None. A check that fails
        says so: silence would read as "checked". Never raises."""
        try:
            from .claim_check import reply_findings, reply_note, request_calls
            text = " ".join(str(b.get("text") or "") for b in completed or ()
                            if isinstance(b, dict) and b.get("type") == "text")
            saved = getattr(self, "_saved_by_panel", False) is True
            findings = reply_findings(text, self._messages, saved)
            from .decision_action import unsaved_line
            self._save_offer = unsaved_line(self, findings, saved)
            from .saved_reasons import beside, note as records_note
            from .unread_facts import UNREAD_NOTE, states_unread_facts
            called = request_calls(self._messages)
            records = beside(records_note(text, self._messages, getattr(self, "_records_empty", None) is True, bool(called)), text)
            from .decision_action import denied
            stands = denied(text)
            if stands:
                records = stands        # what is saved says more than "nobody looked"
            if records:
                ledger["unread_records"] = True
            kept = ""
            if findings:
                if findings.get("unbacked"):
                    ledger["unbacked_claims"] = findings["unbacked"]
                ledger["reply_findings"] = findings
                line = reply_note(text, self._messages, told, saved) or ""
                if self._save_offer:
                    from .save_claims import NOTHING_SAVED, NOTHING_SAVED_YET
                    line = line.replace(NOTHING_SAVED, NOTHING_SAVED_YET)
                if set(findings) != {"unsaved"}:
                    return line + records or None
                kept = line     # words about saving only: the scene checks below still run
            seen = "%s\n%s" % (getattr(self, "_system", ""), getattr(self, "_scene_note", ""))
            from .read_first import was_read
            if not called and states_unread_facts(text, seen) and not was_read(
                    getattr(self, "_read_first", None), getattr(self, "_read_line", ""), text):
                ledger["unread_facts"] = True
                return kept + UNREAD_NOTE + records
            from .truth_gate import NO_EDIT_RAN, nothing_ran
            if nothing_ran(self, text):
                ledger["nothing_ran"] = True
                return kept + NO_EDIT_RAN + records
            if kept or records:
                return kept + records
        except Exception:  # noqa: BLE001 -- the reply stands, labelled
            logger.warning("claim check failed; the reply is labelled not checked", exc_info=True)
            ledger["claim_check_failed"] = True
            return self._CLAIM_CHECK_FAILED
        return None

    def _check_claimed_entries(self, completed, told=()):
        """The lines for a reply that names a menu entry the node isn't on
        (panel/menu_claims.py), and for changed nodes the picture can't show
        (panel/off_display.py), or "". Never raises."""
        try:
            from synapse.panel import menu_claims, off_display
            scope = getattr(self, "_request_scope", None)
            paths = list(scope.created()) if scope is not None else []
            paths += [e.get("node") for e in getattr(self, "_turn_edits", None) or ()]
            text = "\n".join(str(b.get("text") or "") for b in completed or ()
                             if isinstance(b, dict) and b.get("type") == "text")
            paths = [p for p in dict.fromkeys(paths) if isinstance(p, str)]
            return menu_claims.note(text, paths, told) + off_display.note(text, paths)
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.warning("the reply's menu settings were not checked", exc_info=True)
            return ""

    def _say_it_changed(self, watch, emit):
        """The line for a reply that says nothing was changed when a call of this turn did
        change the scene (panel/denied_change.py). Never raises."""
        try:
            from synapse.panel import denied_change
            from synapse.panel.claim_check import _may_have_changed, _message_text, _receipt_call, request_calls
            from synapse.panel.history_view import keep_line
            last = self._messages[-1] if self._messages else {}
            if last.get("role") != "assistant" or not any(
                    _may_have_changed(call) and not (isinstance(call.get("result"), dict) and call["result"].get("unchanged"))
                    for call in map(_receipt_call, request_calls(self._messages))):
                return          # what changed is the artist's own work then
            line = denied_change.line(_message_text(last), getattr(watch, "changes", ()))
            if line:
                emit("\n\n" + line)
                keep_line(self._messages, line)
        except Exception:  # noqa: BLE001 -- the list of changes below is right without the line
            logger.warning("the reply was not compared with what changed", exc_info=True)

    def _asked(self):
        """The artist's newest message, or ""."""
        from synapse.panel.claim_check import _message_text, _request_start
        messages = [m for m in getattr(self, "_messages", None) or () if isinstance(m, dict)]
        return _message_text(messages[_request_start(messages)]) if messages else ""

    def _replied_before(self):
        """SYNAPSE's reply right before the artist's newest message, or ""."""
        from synapse.panel.claim_check import _message_text, _request_start
        messages = [m for m in getattr(self, "_messages", None) or () if isinstance(m, dict)]
        said = [m for m in messages[:_request_start(messages)] if m.get("role") == "assistant"] if messages else []
        return _message_text(said[-1]) if said else ""

    def _made(self):
        """The nodes this request created."""
        scope = getattr(self, "_request_scope", None)
        return list(scope.created()) if scope is not None else []

    def _say_other_node(self):
        """The line for a request that named a node no edit reached (panel/named_node.py),
        or "". Never raises."""
        try:
            from synapse.panel.claim_check import request_calls
            from synapse.panel.named_node import note, untouched
            calls = request_calls(self._messages)
            return (note(self._asked(), calls, getattr(self, "_last_astray", None))
                    or ("" if self._made() else untouched(self._asked(), calls, getattr(self, "_open_network", ""))))
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.debug("the node the request names was not checked", exc_info=True)
            return ""

    def _say_what_was_read(self, completed):
        """What SYNAPSE read for a question and the reply leaves out or denies
        (panel/read_first.py), or "". Never raises."""
        try:
            from synapse.panel.read_first import held_note, lines, note
            text = "\n".join(str(b.get("text") or "") for b in completed or ()
                             if isinstance(b, dict) and b.get("type") == "text")
            from synapse.panel import counted
            from synapse.panel.material_home import unsettled
            return ((note(getattr(self, "_read_first", None), self._asked(), text) if lines() else "") + held_note(self) + counted.note(self, text)
                    + ("" if self._made() else unsettled(getattr(self, "_material_home", None), text)))
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.debug("the reply was not compared with what was read", exc_info=True)
            return ""

    def _say_not_looked(self, completed, told=(), other=False):
        """The lines for a warning the reply leaves out, and for words about the picture
        when nobody looked at one (panel/unlooked.py), or "". Never raises."""
        try:
            from synapse.panel.claim_check import _message_text, _request_start, earlier_calls, request_calls
            from synapse.panel.unlooked import note
            messages = [m for m in self._messages if isinstance(m, dict)]
            asked = _message_text(messages[_request_start(messages)]) if messages else ""
            text = "\n".join(str(b.get("text") or "") for b in completed or ()
                             if isinstance(b, dict) and b.get("type") == "text")
            return note(text, request_calls(self._messages), earlier_calls(self._messages), told, asked,
                        nodes=not other)
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.debug("the reply's words about the picture were not checked", exc_info=True)
            return ""

    def _say_no_render(self, completed):
        """The line for a request that asks for a picture (panel/render_note.py), or ""."""
        try:
            from synapse.panel.claim_check import _message_text, _request_start
            from synapse.panel.render_note import note
            messages = [m for m in self._messages if isinstance(m, dict)]
            text = "\n".join(str(b.get("text") or "") for b in completed or ()
                             if isinstance(b, dict) and b.get("type") == "text")
            return note(_message_text(messages[_request_start(messages)]), text) if messages else ""
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.debug("the render line was not added", exc_info=True)
            return ""

    def _say_not_set(self, told=None):
        """A line for each value the artist typed that the scene doesn't have
        (panel/asked_values.py), or "". Never raises."""
        try:
            from synapse.panel.asked_values import note
            from synapse.panel.claim_check import _message_text, _request_start
            messages = [m for m in self._messages if isinstance(m, dict)]
            scope = getattr(self, "_request_scope", None)
            paths = list(scope.created()) if scope is not None else []
            paths += [e.get("node") for e in getattr(self, "_turn_edits", None) or ()]
            paths = [p for p in dict.fromkeys(paths) if isinstance(p, str)]
            return note(_message_text(messages[_request_start(messages)]), paths, told) if messages else ""
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.debug("the values asked for were not compared", exc_info=True)
            return ""

    def _starting_brightness(self, completed):
        """The line that names a new light's starting Exposure when the reply
        leaves it out (panel/exposure_hold.py), or "". Never raises."""
        try:
            from .claim_check import request_calls
            from .exposure_hold import starting_note
            scope = getattr(self, "_request_scope", None)
            left = getattr(self, "_exposure_left", False) is True
            if scope is None or (getattr(self, "_exposure_value_turn", False) is True and not left
                                 and not getattr(self, "_exposure_left_out", None)):
                return ""
            text = " ".join(str(b.get("text") or "") for b in completed or ()
                            if isinstance(b, dict) and b.get("type") == "text")
            return starting_note(text, request_calls(self._messages),
                                 (lambda node: bool(node)) if left else scope.covers,
                                 *([scope.covers] if left else []))
        except Exception:  # noqa: BLE001 -- the reply stands without the line
            logger.debug("starting brightness not checked", exc_info=True)
            return ""

    def _say_camera_stayed(self):
        """What the model tried to move on a request for a lens (panel/lens_hold.py), and which part of a thing a camera
        couldn't be aimed at (panel/camera_part.py), or ""."""
        from synapse.panel import camera_part, lens_hold
        line = lens_hold.note(self) + camera_part.note(self)
        self._lens_held, self._camera_moved, self._camera_part = None, None, None     # said once
        return line

    def _tell_the_camera(self, emit):
        """The same line where a turn ended without a last reply: cut off, stuck, a recipe, an error."""
        line = self._say_camera_stayed()
        if line:
            emit(line)
            from synapse.panel.history_view import keep_line
            keep_line(self._messages, line)

    def _record_turn_check(self, ledger):
        """Build the turn's self-check record from the ledger row as the turn
        ends, keep it as ``last_turn_check`` and return it. The request
        record is still open here (run() closes it after the loop). Never
        raises: returns None when the record cannot be built."""
        try:
            from .turn_check import build_turn_check, reply_text
            scope = getattr(self, "_request_scope", None)
            made = scope.created() if scope is not None else []
            messages = getattr(self, "_messages", None)
            record = build_turn_check(messages, made, ledger, reply_text(messages))
            if getattr(self, "_saved_by_panel", False) is True:
                (record.get("unbacked") or {}).pop("unsaved", None)
            self.last_turn_check = record
            return record
        except Exception as exc:  # noqa: BLE001 -- bookkeeping only
            logger.debug("turn check not recorded: %s", exc)
            self.last_turn_check = None   # never a stale record beside a None row
            return None

    def _note_changed_node(self, tool_name, tool_input, result):
        """The nodes this request changed, whatever the tool: the wrong-node stop
        says whether the named one is among them. Never raises."""
        try:
            from synapse.panel.claim_check import _changes_scene
            from synapse.panel.named_node import _CHANGES_ANYTHING, _only_looked
            from synapse.panel.turn_check import _changed_node
            call = {"name": tool_name, "input": tool_input, "result": result}
            if (not _changes_scene(tool_name) or _only_looked(call)
                    or getattr(self, "_last_tool_noop", False)):
                return
            if any(part in tool_name for part in ("render", "report", "doctor")):
                return                      # it names a node and leaves it as it was
            node = _changed_node(tool_name, tool_input or {}, result)
            if not node and "create" in tool_name and isinstance(result, dict):
                node = str(result.get("path") or "")
            if node or any(part in tool_name for part in _CHANGES_ANYTHING):
                self.__dict__.setdefault("_changed_nodes", []).append(node)
        except Exception:  # noqa: BLE001 -- bookkeeping only
            logger.debug("the changed node was not kept", exc_info=True)

    def _note_request_effects(self, tool_name, tool_input, result):
        """Keep the request record current after a successful call: add the
        nodes it created, drop the nodes it deleted, and keep its edits for a
        decision saved later in the turn. Never raises."""
        from synapse.panel.decision_hold import edits
        self._turn_edits = (getattr(self, "_turn_edits", None) or []) + [e for e in edits(tool_name, tool_input) if e["node"]]
        self._note_changed_node(tool_name, tool_input, result)
        scope = getattr(self, "_request_scope", None)
        if scope is None:
            return
        try:
            from synapse.core import request_scope as _rs
            scope.record(_rs.created_paths_from_result(tool_name, result))
            if tool_name == "houdini_delete_node" and isinstance(tool_input, dict):
                scope.forget(tool_input.get("node"))
        except Exception as exc:  # noqa: BLE001 -- bookkeeping only
            logger.debug("request record not updated: %s", exc)

    def _emit_landed(self, tool_name, summary, result, misses):
        """Status for a tool that ran: 'done', or 'warn' when it reported misses.

        TT-1: a result can succeed and still say part of it did not land
        (cook_error, parms_missed, ...). That used to reach the panel as a clean
        'done'. A miss is a 'warn' that names each miss; the tool_result stays
        is_error False because the work it did exists and the model must still
        read the payload. The warn detail is the misses, not the undo receipt:
        the status line shows the receipt INSTEAD of the detail when one leads.
        """
        if misses:
            self.tool_status.emit(tool_name, "warn", "; ".join(misses)[:120])
        else:
            self.tool_status.emit(tool_name, "done", with_undo_receipt(summary, result))

    def _checked_vision(self):
        """The same current capability decision applies to either tool route."""
        facts = getattr(self._provider, "_connection_facts", None)
        capabilities = facts.capabilities if facts is not None and facts.fresh() else None
        if capabilities is not None:
            return "vision" in capabilities
        if getattr(self._provider, "_automatic_requirements", None) is not None:
            return False
        return None

    # ------------------------------------------------------------------
    # Off-main fallback dispatch (bridge-DOWN path)
    # ------------------------------------------------------------------

    def _get_offmain_executor(self):
        """Lazily build the ToolExecutor used for the off-main fallback.

        Built on the worker thread on first use. ``ToolExecutor`` subclasses
        ``QObject``; constructing it parentless on a background thread gives it
        this thread's affinity, which is safe here because the off-main path
        never drives its Qt signals (``execute_tool_off_main`` skips the
        ``preflight_warning`` emit and never touches ``tool_requested``). The
        handler it lazy-loads routes all ``hou.*`` work through ``run_on_main``
        regardless of which executor instance owns it.
        """
        if self._offmain_executor is None:
            from .tool_executor import ToolExecutor
            self._offmain_executor = ToolExecutor()
        return self._offmain_executor

    def _dispatch_off_main(self, request: ToolRequest) -> None:
        """Spawn the daemon thread that runs the tool off the main thread.

        Thin instance wrapper around :func:`_spawn_off_main_tool_thread` so the
        executor is resolved via :meth:`_get_offmain_executor`.
        """
        executor = self._get_offmain_executor()
        _spawn_off_main_tool_thread(executor, request)

    # ------------------------------------------------------------------
    # F2 retry circuit-breaker (pure decision: panel/retry_breaker.py)
    # ------------------------------------------------------------------

    def _note_abandon(self, cmd_key) -> None:
        self._retry_abandons[cmd_key] = self._retry_abandons.get(cmd_key, 0) + 1

    def _note_may_have_run(self, cmd_key, said) -> None:
        """Remember a failed call that may have run, when a second one would add
        something. The record is this request's only: the artist can ask again."""
        from synapse.panel.truth_gate import _LEFT_SOMETHING
        from synapse.panel.worker_policy import _TOOL_INDEX
        name = cmd_key[0]
        if name not in _TOOL_INDEX or name in _REPEAT_SAFE or not _may_mutate(name):
            return
        if '"outcome": "unknown_outcome"' in str(said) or _LEFT_SOMETHING.search(str(said)):
            if getattr(self, "_may_have_run", None) is None:
                self._may_have_run = set()
            self._may_have_run.add(cmd_key)

    def _check_retry_breaker(self, cmd_key):
        """Return the breaker sentence to stop this re-issue, or None.

        Opens only after ABANDON_THRESHOLD consecutive abandoned attempts of
        the SAME command AND with the F4 in-flight register
        (current_main_thread_holder — NEVER stall_state(), which is
        deferred-path-only and blind to the inline class this polices) showing
        a live holder. A cleared register means the prior hold finished
        between iterations, so the retry is safe and history resets.
        """
        abandons = self._retry_abandons.get(cmd_key, 0)
        if abandons < ABANDON_THRESHOLD:
            return None
        try:
            from synapse.server.main_thread import current_main_thread_holder
            holder = current_main_thread_holder()
        except Exception:
            holder = None
        msg = breaker_message(holder, abandons)
        if msg is not None:
            return msg
        if holder is None:
            self._retry_abandons.pop(cmd_key, None)
        return None

    # ------------------------------------------------------------------
    # Integrity tracking (best-effort)
    # ------------------------------------------------------------------

    def _track_integrity(self, result: dict | None) -> None:
        """Extract and record integrity block from tool result."""
        if not result or not isinstance(result, dict):
            return
        try:
            # MCP results may nest integrity in content or at top level
            integrity = None
            if "_integrity" in result:
                integrity = result["_integrity"]
            elif "content" in result and isinstance(result["content"], list):
                for item in result["content"]:
                    if isinstance(item, dict) and "text" in item:
                        try:
                            parsed = json.loads(item["text"])
                            if isinstance(parsed, dict) and "_integrity" in parsed:
                                integrity = parsed["_integrity"]
                                break
                        except (json.JSONDecodeError, TypeError):
                            pass

            if integrity and isinstance(integrity, dict):
                from synapse.panel.session_integrity import get_tracker
                tracker = get_tracker()
                tracker.record(integrity)

                # Surface the roll-up to the panel's fidelity readout (Mile 4).
                # Best-effort: a failing emit must never break the tool result.
                try:
                    self.integrity_updated.emit(tracker.summary())
                except Exception:
                    pass

                # Warn on low fidelity
                fidelity = integrity.get("fidelity", 1.0)
                if fidelity < 1.0:
                    logger.warning(
                        "Integrity violation: fidelity=%.2f op=%s",
                        fidelity, integrity.get("operation", "unknown"),
                    )
        except Exception:
            pass  # Never break tool dispatch for integrity tracking

    # ------------------------------------------------------------------
    # RETINA render receipt (best-effort, worker-thread compute)
    # ------------------------------------------------------------------

    def _emit_render_receipt(self, tool_name: str, result) -> None:
        """Compute the render's RETINA T0 (file-truth) receipt on THIS worker
        thread — where the manifest + EXR-header file I/O belongs — and emit it
        to the panel.

        Only render tools emit at all, so a non-render tool never disturbs a
        prior receipt. A render whose result carries a written manifest emits the
        real perception event; a render with no ``retina``/manifest emits
        ``None`` (an honest 'no receipt'), never a faked pass. Read-only: the
        panel path NEVER writes the sidecar (no ``emit_verdict``), and a receipt
        failure never breaks the tool result."""
        if "render" not in (tool_name or "").lower():
            return
        event = None
        try:
            from synapse.panel.render_receipt import compute_receipt
            event = compute_receipt(tool_name, result)
        except Exception:
            event = None
        try:
            self.render_receipt.emit(event)
        except Exception:
            pass
        try:
            from synapse.panel.render_check import check_for, why_not
            check = check_for(result, event)
            if check is not None:
                self.render_check_due.emit(check)
            else:
                line = why_not(result, event)
                if line:
                    self.render_check_due.emit({"line": line})
        except Exception as exc:  # noqa: BLE001 -- never breaks the tool result
            logger.warning("render check not started: %s", exc)


# ----------------------------------------------------------------------
# Headless turn execution (the bench's entry point)
# ----------------------------------------------------------------------

def run_turn_blocking(prompt: str, timeout: int = 90, system_prompt: str = None,
                      messages: list[dict] = None, provider=None) -> list[dict]:
    """Drive ONE full turn synchronously, with no Qt event loop and no panel.

    Built for `harness/bench/run_bench.py`, which scores SYNAPSE by driving the
    same stack an artist drives. It must be the same path, or the score measures
    something nobody uses.

    Why this can be synchronous: `ClaudeWorker.run()` is a thin wrapper --
    resolve the key, call `_conversation_loop`, emit done. `_conversation_loop`
    is a plain method. We construct the worker, never `start()` it, and call the
    loop directly on the caller's thread.

    Why tools still work without the panel: `_execute_tool_block` tries the
    local MCP endpoint first, which is worker-thread safe and needs no Qt
    wiring. The signal-based main-thread fallback is what the panel provides;
    headless simply never reaches it. If MCP is down, the tool call fails --
    loudly, as a tool error in the transcript, not as a silent skip.

    Signals emitted with nothing connected are no-ops, so the worker's
    `tool_status` / `token_received` chatter costs nothing here.

    Raises rather than returning empty. A missing key or a dead bridge is an
    INFRASTRUCTURE failure, and the bench must record it as `inconclusive`, not
    as a competence failure. It tells them apart by type and by the "headless turn:"
    prefix; any other error out of here is a crash, and counts against the score. Returning [] would let the scorer read a broken
    install as a model that cannot build a sphere -- the exact confusion this
    whole codebase's UNKNOWN rule exists to prevent.

    Args:
        prompt:        the artist's message, verbatim.
        timeout:       hard ceiling in seconds. Fixed budget is the discipline
                       that makes bench runs comparable; a turn that needs
                       longer has failed. Enforced by a watchdog that sets the
                       worker's abort flag -- the loop checks it between API
                       calls and tool blocks.
        system_prompt: overrides the default. None builds the shipped prompt.
        messages:      prior turns, for multi-turn tasks. None starts fresh.
        provider:      engine override; None takes the Claude floor.

    Returns:
        The full message list after the turn, Anthropic format -- the same
        thing `ClaudeWorker.get_messages()` hands the panel.
    """
    import threading
    from synapse.core.manual_history import requests_history, stop_message
    if requests_history(prompt):
        raise RuntimeError(stop_message(prompt))

    if system_prompt is None:
        try:
            from synapse.panel.system_prompt import build_system_prompt
            system_prompt = build_system_prompt({})
        except Exception:
            # An empty system prompt makes the model EXPLAIN build requests
            # instead of executing them (see _build_system_prompt in
            # synapse_panel.py). Better to say so than to score the fallout.
            raise RuntimeError(
                "headless turn: system prompt unavailable; an empty prompt "
                "makes the model narrate instead of build, which would score "
                "as incompetence rather than as the harness fault it is")

    convo = list(messages or [])
    convo.append({"role": "user", "content": prompt})

    worker = ClaudeWorker(convo, system_prompt=system_prompt,
                          provider=provider)

    # Headless tool dispatch must NOT go off-main.
    #
    # _spawn_off_main_tool_thread exists so the handler's run_on_main calls take
    # the DEFERRED path -- correct in a graphical Houdini, where the marshal
    # hands work to the GUI main thread via hdefereval. Headless hython has no
    # hdefereval and no event loop, so that spawn guarantees the marshal fails:
    # every mutating tool then records main_thread_executed=False and the
    # integrity envelope reports hash_unavailable.
    #
    # Here the caller IS the main thread, so running the tool inline lands it
    # exactly where the marshal was trying to put it. Fast path 2 in
    # main_thread.run_on_main (the ident check) then handles it without ever
    # importing hdefereval. This is the goal of the deferral, not a bypass of it.
    #
    # Scoped to this instance. The panel's dispatch is untouched.
    def _dispatch_inline(request, _w=worker):
        _w._get_offmain_executor().execute_tool_off_main(request)

    worker._dispatch_off_main = _dispatch_inline

    from synapse.model_access import local_only_refusal
    from synapse.panel.connections import provider_spec
    try:
        endpoint = provider_spec(worker._provider).endpoint
    except Exception:  # noqa: BLE001 -- logged; an unreadable address fails closed below
        logger.warning("headless turn: the engine's service address could not be read; "
                       "it is treated as off this machine", exc_info=True)
        endpoint = ""   # no host: never loopback, so Local only refuses; off, nothing changes
    refused = local_only_refusal(endpoint)
    if refused:  # Local only: no key is read for a service off this machine
        raise RuntimeError("headless turn: %s" % refused)
    api_key = worker._provider.resolve_key()
    if not api_key:
        raise RuntimeError("headless turn: %s"
                           % worker._provider.key_error_message())

    # Fixed budget. abort() is cooperative -- the loop honours it between API
    # calls and tool blocks, so a turn wedged inside one long tool call can
    # overrun. That is a real limit, stated rather than hidden.
    timer = threading.Timer(timeout, worker.abort)
    timer.daemon = True
    # The same request record run() opens: the unlock and delete rules read it
    # (core/request_scope.py), so a headless turn is judged as a panel one is.
    from synapse.core import request_scope as _request_scope
    worker._request_scope = _request_scope.begin("headless")
    from synapse.core import undo_record
    undo_record.begin(prompt)
    from synapse.panel import read_first
    read_first.begin(worker)
    worker._describe_request()
    timer.start()
    try:
        # As run() does: a small model gets the tools and prompt that fit its window.
        worker._tools = worker._offer_recipes(worker._turn_tools(
            worker._tools, worker._fit_roster_to_window(worker._tools)))
        from synapse.panel.saved_reasons import open_records
        open_records(worker)
        from synapse.panel.truth_gate import open_scene
        open_scene(worker)
        worker._conversation_loop(api_key)
    finally:
        timer.cancel()
        _request_scope.end(worker._request_scope)
        worker._request_scope = None
        worker._model_scope.active = False
        grant = getattr(worker._provider, "_model_grant", None)
        if grant is not None:
            grant.release()

    if worker._abort:
        raise TimeoutError("headless turn exceeded its %ss budget" % timeout)

    return worker.get_messages()
