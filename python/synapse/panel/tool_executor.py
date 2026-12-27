"""
Main-Thread Tool Executor -- Qt signal/slot bridge for Houdini panel.

The Claude API worker runs on a QThread and cannot call hou.* directly.
This module provides a ToolRequest + ToolExecutor pair that bridges the gap:

  1. Worker creates a ToolRequest (with a threading.Event)
  2. Worker emits a Qt signal carrying the request
  3. Qt's AutoConnection delivers the signal to ToolExecutor on the main thread
  4. ToolExecutor dispatches through SynapseHandler (which calls hou.*)
  5. ToolExecutor sets request.result/error and fires request.done
  6. Worker's request.done.wait() unblocks

All hou.* calls happen on the main thread. The worker never touches hou.

An optional MCP dispatch path is available via :func:`try_mcp_tool_call`.
Worker threads can call this *before* emitting the Qt signal to route
through the local hwebserver MCP endpoint, gaining resilience (circuit
breaker, rate limiter), journal logging, and session tracking for free.
The MCP path must NOT be called from the main thread (deadlock risk with
hdefereval).
"""

from __future__ import annotations

import http.client
import json
import logging
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

try:
    from PySide6 import QtCore
except ImportError:
    from PySide2 import QtCore

from synapse.core.withheld_tools import WITHHELD

from .tool_bridge import get_tool_dispatch

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Panel inline-duration instrumentation (main-thread Qt slot path)
# ---------------------------------------------------------------------------
# The inline path runs the whole tool dispatch on Houdini's main thread — the
# thread that pumps the Qt event loop — so a slow op stalls the loop for its
# entire duration (the 127KB-dump execute_python: >5000ms → heartbeat 10.19s,
# freeze_count=1). server/main_thread.main_thread_direct samples only the inner
# hou fn(); this counter captures the FULL inline tool cost the artist feels as
# a freeze and names the slow tool so the contributor is attributable.

PANEL_INLINE_SLOW_MS = 1000.0  # a single inline op over this is logged as slow

_panel_inline_lock = threading.Lock()
_panel_inline_stats = {
    # MAIN-THREAD dispatches only. These are the samples that mean "the Qt loop
    # was stalled this long"; nothing else may be added to them.
    "count": 0,
    "sum_ms": 0.0,
    "max_ms": 0.0,
    "slow_count": 0,
    "slowest_tool": None,
    # OFF-MAIN dispatches, counted separately (FREEZE_FORENSICS_20260731 §2,
    # "Follow-on defect"). Before this split, _dispatch recorded daemon-thread
    # wall-time into the counters above and logged it as main-thread time. The
    # forensics recorded that this "corrupted forensics this run and will
    # corrupt the next one" — an off-main dispatch stalls no Qt loop, so
    # attributing it as a freeze contribution sends the next investigator at
    # the wrong mechanism. Kept rather than dropped: the duration is still
    # useful, it simply is not main-thread hold time.
    "offmain_count": 0,
    "offmain_sum_ms": 0.0,
    "offmain_max_ms": 0.0,
    "offmain_slowest_tool": None,
}


def _record_panel_inline(tool_name: str, ms: float, on_main: bool = True) -> None:
    """Record one tool-dispatch duration, attributed by REAL thread identity.

    ``on_main`` must come from an actual thread-identity check at execution
    time, never from a proxy flag such as which entrypoint was used — a proxy
    is exactly what rotted the previous version of this counter.
    """
    with _panel_inline_lock:
        if not on_main:
            _panel_inline_stats["offmain_count"] += 1
            _panel_inline_stats["offmain_sum_ms"] += ms
            if ms > _panel_inline_stats["offmain_max_ms"]:
                _panel_inline_stats["offmain_max_ms"] = ms
                _panel_inline_stats["offmain_slowest_tool"] = tool_name
            return
        _panel_inline_stats["count"] += 1
        _panel_inline_stats["sum_ms"] += ms
        if ms > _panel_inline_stats["max_ms"]:
            _panel_inline_stats["max_ms"] = ms
            _panel_inline_stats["slowest_tool"] = tool_name
        if ms >= PANEL_INLINE_SLOW_MS:
            _panel_inline_stats["slow_count"] += 1


def panel_inline_stats() -> dict:
    """Snapshot of the panel inline (main-thread) tool-duration counters.

    Copy — safe to serialize into telemetry. Complements
    ``main_thread.main_thread_direct_stats()``: that samples the inner hou fn()
    duration, this is the full inline tool dispatch the Qt loop blocks on.
    """
    with _panel_inline_lock:
        return dict(_panel_inline_stats)


def reset_panel_inline_stats() -> None:
    """Test/diagnostic helper — zero the panel inline counters."""
    with _panel_inline_lock:
        _panel_inline_stats["count"] = 0
        _panel_inline_stats["sum_ms"] = 0.0
        _panel_inline_stats["max_ms"] = 0.0
        _panel_inline_stats["slow_count"] = 0
        _panel_inline_stats["slowest_tool"] = None
        _panel_inline_stats["offmain_count"] = 0
        _panel_inline_stats["offmain_sum_ms"] = 0.0
        _panel_inline_stats["offmain_max_ms"] = 0.0
        _panel_inline_stats["offmain_slowest_tool"] = None


# ---------------------------------------------------------------------------
# ToolRequest -- data object shared between worker thread and main thread
# ---------------------------------------------------------------------------

@dataclass
class ToolRequest:
    """Request object passed from worker thread to main-thread executor.

    The worker creates this, emits it via signal, then calls
    ``done.wait(timeout=30.0)`` to block until the executor finishes.

    Attributes:
        tool_use_id: The ``id`` from the Anthropic API tool_use content block.
        tool_name:   MCP tool name (e.g. ``"create_node"``).
        tool_input:  Tool arguments dict from the API.
        result:      Set by executor on success (response.data).
        error:       Set by executor on failure (error message string).
        failure:     Set by executor on failure: the handler's payload (which
                     can carry the machine-readable write receipt) or the
                     raising exception. ``error`` alone loses that evidence.
        done:        Threading event -- set by executor when processing is complete.
    """
    tool_use_id: str
    tool_name: str
    tool_input: dict
    result: Any = field(default=None, repr=False)
    error: Optional[str] = None
    failure: Any = field(default=None, repr=False)
    done: threading.Event = field(default_factory=threading.Event, repr=False)


# ---------------------------------------------------------------------------
# MCP local client (lightweight -- stdlib only)
# ---------------------------------------------------------------------------

class MCPUnavailable(ConnectionError):
    """No tool request was sent; local fallback is safe."""

    outcome_code = "bridge.unreachable"  # synapse.core.outcomes (Level 1, M1)


class MCPOutcomeUnknown(RuntimeError):
    """A tool request may have run; it must not be dispatched again."""

    outcome_code = "transport.reply_lost"  # synapse.core.outcomes (Level 1, M1)


class _MCPLocalClient:
    """Lightweight JSON-RPC client for the local hwebserver MCP endpoint.

    Uses http.client (stdlib) so there are zero external dependencies.
    Manages a single MCP session with auto-initialize on first use.

    NOT safe to use from the main thread -- the MCP endpoint dispatches
    tool calls back to the main thread via hdefereval, so calling from
    the main thread would deadlock.
    """

    def __init__(self):
        self._session_id: Optional[str] = None
        self._port: Optional[int] = None
        self._lock = threading.Lock()

    def _detect_port(self) -> Optional[int]:
        """Peek the running adapter, then this host's published endpoint.

        Never import a server or call HOM off-thread: the adapter module is
        consulted only if it is already loaded, and the endpoint file is a
        plain read that must name this very process (pid match)."""
        adapter = sys.modules.get("synapse.server.hwebserver_adapter")
        if adapter is not None and getattr(adapter, "_running", False) is True:
            port = getattr(adapter, "_port", None)
            if type(port) is int and 0 < port < 65536:
                return port
        import os
        try:
            from synapse.server.bridge_endpoint import bridge_file
            with open(bridge_file(), encoding="utf-8") as stream:
                endpoint = json.loads(stream.read(16384))
            port = endpoint.get("port")
            if (endpoint.get("pid") == os.getpid() and type(port) is int
                    and 0 < port < 65536):
                return port
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        return None

    @property
    def available(self) -> bool:
        """Check if MCP endpoint is likely reachable.

        A newly detected port replaces the cached one and drops the session
        (a restarted endpoint cannot inherit the old Mcp-Session-Id). Losing
        discovery alone keeps the cached port: only a failed request on it
        (see _post) invalidates it, so no HOM probe is ever needed."""
        port = self._detect_port()
        with self._lock:
            if port is not None and port != self._port:
                self._session_id = None
                self._port = port
            return self._port is not None

    @staticmethod
    def _session_gone(body: dict, status: int, data: str) -> dict:
        """A session-gate refusal (HTTP 400 or 404) as a SESSION_INVALID reply."""
        from synapse.mcp.protocol import SESSION_INVALID

        message = "The MCP session is no longer valid (HTTP %d)." % status
        try:
            message = json.loads(data)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass  # keep the plain message; the status alone is the signal
        return {"jsonrpc": "2.0", "id": body.get("id"),
                "error": {"code": SESSION_INVALID, "message": message}}

    def _post(self, body: dict, headers: Optional[dict] = None,
              timeout: float = 35.0) -> dict:
        """POST JSON-RPC to localhost MCP endpoint. Returns parsed response.

        ``timeout`` is per-call (C7): slow tools (render 120s, sequences 600s)
        must not be cut off by a one-size socket budget."""
        request_port = self._port
        if request_port is None:
            raise MCPUnavailable("hwebserver port unknown")

        all_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if headers:
            all_headers.update(headers)
        # The in-process client shares the host's configured local credential.
        # Send it only to loopback; never log or attach it to job packages.
        from synapse.server.auth import get_auth_key
        key = get_auth_key()
        if key:
            all_headers["Authorization"] = "Bearer " + key
        # The panel's per-process identity (artist role under studio RBAC).
        # Same loopback-only rule as the key above; never log it.
        from synapse.server.panel_identity import PANEL_HEADER, panel_token
        all_headers[PANEL_HEADER] = panel_token()

        payload = json.dumps(body, sort_keys=True).encode("utf-8")

        # The numeric loopback address first. On Windows "localhost" resolves to ::1
        # before 127.0.0.1, and against an IPv4-only listener every connect then waits
        # about 2 s before it falls back: 2.01 s against 0.009 s, measured 2026-10-03.
        # "localhost" stays as the fallback for a listener bound to IPv6 only.
        loopback_hosts = ("127.0.0.1", "localhost")
        conn = http.client.HTTPConnection(loopback_hosts[0], request_port, timeout=timeout)
        try:
            # Separate connection establishment from request transmission.
            # Once request() starts, even ConnectionError can mean a lost reply.
            try:
                conn.connect()
            except (OSError, http.client.HTTPException) as first_exc:
                conn.close()
                conn = http.client.HTTPConnection(loopback_hosts[1], request_port, timeout=timeout)
                try:
                    conn.connect()
                except (OSError, http.client.HTTPException) as exc:
                    raise MCPUnavailable("Could not connect to the local MCP endpoint.") from exc
            try:
                conn.request("POST", "/mcp", body=payload, headers=all_headers)
                resp = conn.getresponse()
                data = resp.read().decode("utf-8")
                status = getattr(resp, "status", 200)
                if status in (400, 404) and body.get("method") != "initialize":
                    # Refused at the session gate (MCP Streamable HTTP): nothing was
                    # dispatched, whatever the body says. Level 1, F1b.
                    return self._session_gone(body, status, data)
                result = json.loads(data)
                if not isinstance(result, dict) or not ({"result", "error"} & result.keys()):
                    raise ValueError("Missing JSON-RPC result")
            except Exception as exc:
                if body.get("method") == "tools/call":
                    raise MCPOutcomeUnknown(
                        "The tool reply was lost or unreadable. The tool may "
                        "STILL be running inside Houdini or may have finished. "
                        "Do not retry; check the scene/cook state first."
                    ) from exc
                raise

            # Capture session ID from response headers
            session_hdr = resp.getheader("Mcp-Session-Id")
            # A late reply from the previous endpoint cannot replace the new
            # endpoint's session after a reconnect. _ensure_session owns the
            # non-reentrant lock when it calls here; do not lock it again.
            if session_hdr and self._port == request_port:
                self._session_id = session_hdr

            return result
        except (ConnectionError, OSError, MCPOutcomeUnknown):
            # Only invalidate discovery (a refused connect, or a reply lost
            # after possible dispatch). Do not replay a possibly admitted
            # mutation; the next explicit observation can reconnect by job ID.
            self._port = None
            self._session_id = None
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass  # Cleanup cannot change an already observed result.

    def _ensure_session(self) -> str:
        """Initialize an MCP session if we don't have one."""
        with self._lock:
            if self._session_id is not None:
                return self._session_id

            result = self._post({
                "jsonrpc": "2.0",
                "id": "panel-init-{}".format(int(time.time() * 1000)),
                "method": "initialize",
                "params": {
                    "clientInfo": {
                        "name": "synapse-panel",
                        "version": "1.0.0",
                    },
                    "protocolVersion": "2025-06-18",
                },
            })

            if "error" in result:
                raise ConnectionError(
                    "MCP initialize failed: {}".format(result["error"])
                )

            if self._session_id is None:
                raise ConnectionError("No Mcp-Session-Id in response")

            return self._session_id

    @staticmethod
    def _failure_text(payload: dict) -> str:
        """The message of a tool result flagged isError: its outcome line (Level 1, R-6)."""
        from synapse.core.outcomes import outcome_line

        meta = payload.get("_meta")
        outcome = meta.get("synapse/outcome") if isinstance(meta, dict) else None
        if isinstance(outcome, dict) and outcome.get("outcome"):
            return outcome_line(outcome)
        for item in payload.get("content") or ():
            if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                return item["text"]
        return "The tool failed."

    def call_tool(self, tool_name: str, arguments: dict) -> dict:
        """Call a tool via MCP. Returns the result dict.

        MCPUnavailable proves no tool request was sent. MCPOutcomeUnknown
        forbids fallback after possible dispatch. Tool errors are RuntimeError,
        whether the server answered with a JSON-RPC error or with a result
        flagged isError (Level 1, R-6).
        """
        # An expired or unknown session was refused before dispatch, so the client
        # starts a new session and sends the call once more; a second refusal in a row
        # is an error, not a loop (Level 1, F1a).
        from synapse.mcp.protocol import SESSION_INVALID

        for attempt in (1, 2):
            result = self._call_once(tool_name, arguments)
            error = result.get("error")
            if error is None:
                break
            if error.get("code") == SESSION_INVALID:
                with self._lock:
                    self._session_id = None
                if attempt == 1:
                    continue
            from synapse.core.outcomes import describe

            data = error.get("data") if isinstance(error.get("data"), dict) else {}
            outcome = data.get("outcome")
            exc = RuntimeError(describe(outcome, error.get("message", "Unknown MCP error")))
            # BRAINSTEM-5: keep the server-attached outcome on the exception so
            # the F2 breaker can read WHAT KIND of failure this was instead of
            # re-deriving it from the text.
            if isinstance(outcome, dict) and outcome.get("outcome"):
                exc.outcome = outcome
            raise exc

        payload = result.get("result")
        if not isinstance(payload, dict):
            # None is the caller's definitely-unsent fallback sentinel. Never
            # let an invalid reply reuse it after a tools/call was transmitted.
            raise MCPOutcomeUnknown(
                "The tool reply was invalid after possible execution. "
                "Check the scene before trying the command again."
            )
        if payload.get("isError") is True:
            # The server answered, so the call is never sent again; the panel shows
            # the outcome line, as it does for a JSON-RPC error. The failure's
            # machine-readable receipt (a parm-write record) rides on the
            # exception so a caller that only catches it still has the evidence.
            from synapse.core.tool_results import failure_receipt

            exc = RuntimeError(self._failure_text(payload))
            meta = payload.get("_meta")
            outcome = meta.get("synapse/outcome") if isinstance(meta, dict) else None
            # BRAINSTEM-5: the same attachment for a result flagged isError —
            # the F2 breaker reads the typed outcome, never the prose.
            if isinstance(outcome, dict) and outcome.get("outcome"):
                exc.outcome = outcome
            receipt = failure_receipt(payload)
            if receipt is not None:
                exc.receipt = receipt
            raise exc
        return payload

    def _call_once(self, tool_name: str, arguments: dict) -> dict:
        """One tools/call on the current session; the raw JSON-RPC reply."""
        try:
            session_id = self._ensure_session()
        except Exception as exc:
            # Only initialize has been attempted; no scene operation was sent.
            raise MCPUnavailable("The local MCP session could not be initialized.") from exc

        # C7: budget from the shared per-tool table (+5s margin for the HTTP
        # round trip) instead of a fixed 35s that render/sequence tools blow.
        from synapse.core.timeouts import timeout_for
        return self._post(
            {
                "jsonrpc": "2.0",
                "id": "panel-{}-{}".format(tool_name, int(time.time() * 1000)),
                "method": "tools/call",
                "params": {
                    "name": tool_name,
                    "arguments": arguments,
                },
            },
            headers={"Mcp-Session-Id": session_id},
            timeout=timeout_for(tool_name) + 5.0,
        )

    def reset(self) -> None:
        """Reset the client (e.g., on session expiry)."""
        with self._lock:
            self._session_id = None
            self._port = None


# Module-level MCP client singleton
_mcp_client = _MCPLocalClient()


# ---------------------------------------------------------------------------
# ToolExecutor -- QObject living on the main thread
# ---------------------------------------------------------------------------

class ToolExecutor(QtCore.QObject):
    """Executes Synapse tool calls on Houdini's main thread.

    Created by the panel (which itself lives on the main thread).
    The worker thread connects its signal to :meth:`execute_tool`; Qt's
    ``AutoConnection`` ensures the slot runs on the main thread.

    Usage::

        executor = ToolExecutor()       # in panel setup (main thread)
        worker.tool_signal.connect(executor.execute_tool)

        # In worker thread:
        req = ToolRequest(tool_use_id="tu_abc", tool_name="create_node",
                          tool_input={"type": "geo", "path": "/obj"})
        worker.tool_signal.emit(req)
        req.done.wait(timeout=30.0)
        if req.error:
            ...  # handle error
        else:
            ...  # use req.result
    """

    # Non-blocking heads-up emitted on the main thread BEFORE a heavy inline op
    # runs. (tool_name, advisory_message). The panel may connect this to a
    # status/toast surface; even unconnected it is harmless. It NEVER blocks and
    # NEVER changes the tool result — hou must run on the main thread regardless.
    preflight_warning = QtCore.Signal(str, str)

    #: Escape hatch for the h7 inline guard below. Default False: a tool the
    #: pre-flight predicts is heavy is REFUSED when the dispatch is genuinely
    #: on Houdini's main thread, because at that point no bound is possible
    #: (handlers_render.py:109-113 — "nothing in Python can interrupt the main
    #: thread from the main thread"). Set True only by a caller that has
    #: accepted a GUI freeze for the payload's full duration.
    _allow_heavy_inline = False

    def __init__(self, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._handler = None  # Lazy-loaded SynapseHandler
        self._handler_error: Optional[str] = None  # real import/init failure
        self._last_preflight: Optional[str] = None  # last advisory (diagnostic)
        self._last_preflight_heavy: bool = False    # drives the h7 inline guard

    # ------------------------------------------------------------------
    # Lazy handler initialisation
    # ------------------------------------------------------------------

    def _get_handler(self):
        """Lazy-load SynapseHandler to avoid importing hou at module level.

        Returns the cached handler instance, or None if the import fails
        (e.g. running outside Houdini).
        """
        if self._handler is not None:
            return self._handler

        try:
            from synapse.server.handlers import SynapseHandler
            self._handler = SynapseHandler()
            self._handler_error = None
            logger.debug("SynapseHandler initialised for ToolExecutor")
        except Exception as exc:
            # Capture the REAL failure. This is most often
            # `ModuleNotFoundError: No module named 'shared'` — a packaging /
            # sys.path problem, NOT a Houdini issue. The old generic message
            # masked it and made the model report a phantom "hou not responding".
            self._handler_error = "{}: {}".format(type(exc).__name__, exc)
            logger.exception("Failed to import/create SynapseHandler")
            # Leave self._handler as None so we retry next call
        return self._handler

    # ------------------------------------------------------------------
    # Pre-flight heads-up (TASK 1)
    # ------------------------------------------------------------------

    def _preflight(self, request: ToolRequest, emit: bool = True) -> None:
        """Cheap pre-flight before a tool dispatch.

        Estimates cost from the tool name + input shape (no round-trip). If the
        op is heavy enough to briefly freeze the Qt loop, log a warning (so the
        freeze is attributable) and — when ``emit`` is True — emit a non-blocking
        advisory the panel can surface. Does NOT block or change the result —
        best-effort only.

        ``emit=False`` is used on the off-main path: ``preflight_warning`` is a
        Qt signal owned by a QObject whose thread affinity may not be the main
        thread there, so emitting across threads is avoided. The
        ``logger.warning`` is thread-safe and is always kept — it is the
        load-bearing part.
        """
        # Reset first: a stale True from the previous request must never leak
        # into this one and refuse a light tool.
        self._last_preflight_heavy = False
        try:
            from synapse.panel.bridge_adapter import estimate_inline_cost
            heavy, message = estimate_inline_cost(request.tool_name, request.tool_input)
        except Exception:
            return  # never let pre-flight failure affect the actual dispatch

        if not heavy:
            return

        self._last_preflight_heavy = True
        self._last_preflight = message
        logger.warning("Pre-flight advisory — %s", message)
        if emit:
            try:
                self.preflight_warning.emit(request.tool_name, message)
            except Exception:
                pass  # signal surface is optional; the log is the load-bearing part

    # ------------------------------------------------------------------
    # Main-thread slot
    # ------------------------------------------------------------------

    @QtCore.Slot(object)
    def execute_tool(self, request: ToolRequest) -> None:
        """Execute a tool request on the main thread.

        Connected to the worker's signal via Qt AutoConnection, which
        guarantees this runs on the thread that owns the ToolExecutor
        (the main thread).

        Args:
            request: The ToolRequest to process. On return, either
                ``request.result`` or ``request.error`` will be set,
                and ``request.done`` will be signalled.
        """
        try:
            self._dispatch(request, emit_preflight=True)
        finally:
            # ALWAYS signal done -- the worker thread is blocking on this
            request.done.set()

    # ------------------------------------------------------------------
    # Pure dispatch helper (shared by the main-thread slot + the off-main path)
    # ------------------------------------------------------------------

    def _dispatch(self, request: ToolRequest, emit_preflight: bool = True) -> None:
        """Resolve the tool, run the handler, and map the response onto the
        request. Sets ``request.result`` OR ``request.error``. Does NOT touch
        ``request.done`` and does NOT spawn threads — the caller owns both.

        This is the exact body the historical ``execute_tool`` slot ran, pulled
        out unchanged so it can be invoked from two threading contexts:

          * ``execute_tool`` (the @Slot) — on the main thread (Qt
            AutoConnection). ``emit_preflight=True`` so the panel advisory
            signal fires exactly as before.
          * ``execute_tool_off_main`` — on a daemon thread the worker spawns
            when the MCP path is down. ``emit_preflight=False`` (the Qt signal
            is main-thread-affined; the thread-safe ``logger.warning`` still
            fires). Because the caller is NOT the main thread, every
            ``run_on_main`` call inside ``handler.handle`` takes the DEFERRED
            path (bounded, interleaved with UI events, per-tool timeout)
            instead of Fast path 2 inline. That is the strictly-intended
            behaviour — see module docstring lines 20-21 on why MCP (and now
            the fallback) must not run on the main thread.
        """
        try:
            from synapse.core.manual_history import STOP, includes_history
            if includes_history(request.tool_name, request.tool_input):
                request.error = STOP
                return
            # 0. Pre-flight heads-up (TASK 1): cheap cost estimate; warn + emit a
            # non-blocking advisory if this op may briefly freeze the loop.
            self._preflight(request, emit=emit_preflight)

            # h7 INLINE GUARD — FREEZE_FORENSICS_20260731 §5 item 1 (PRIMARY).
            #
            # Thread identity is read HERE, from the real thread, not inferred
            # from which entrypoint was used. execute_tool (the Qt slot) and
            # execute_tool_off_main (a daemon thread) both land in _dispatch,
            # and only the first one can stall the Qt loop.
            #
            # Why refuse rather than time-box: once a payload is executing on
            # the main thread it cannot be interrupted from the main thread
            # (handlers_render.py:109-113). The v5.40.1 class-3 fix bounded the
            # caller's WAIT and never the running payload, which is precisely
            # why freezes continued after it — 8 of them on 2026-07-31, up to
            # 44.4s. A guard that refuses BEFORE entry is the only mechanism
            # that can work, and it is the same shape as the render
            # foreground_guard that already protects the render path.
            #
            # In production today this should never fire: the worker dispatches
            # off-main (claude_worker.py:348-374) and h9's tool_requested wire
            # has zero emitters. It exists so that if that wire is ever armed,
            # the result is one refused tool with an actionable message instead
            # of a 46-second frozen UI.
            _on_main = threading.current_thread() is threading.main_thread()
            from synapse.core.farm_contract import is_farm_control
            if _on_main and is_farm_control(request.tool_name):
                request.error = "Render commands need the background connection. No job command was sent."
                return
            if (_on_main and self._last_preflight_heavy
                    and not self._allow_heavy_inline):
                request.error = (
                    "Refused to run %r inline on Houdini's main thread: the "
                    "pre-flight predicts a heavy payload, and a payload already "
                    "running on the main thread cannot be interrupted from the "
                    "main thread — the UI would freeze for its full duration "
                    "with no bound. %s Re-dispatch via execute_tool_off_main(), "
                    "or set _allow_heavy_inline=True to accept the freeze "
                    "deliberately." % (request.tool_name,
                                       self._last_preflight or "")
                ).strip()
                logger.warning(
                    "h7 guard refused inline main-thread dispatch of %r "
                    "(heavy pre-flight)", request.tool_name,
                )
                return

            # 1. Resolve tool name to (command_type, payload_builder)
            dispatch = get_tool_dispatch(request.tool_name)
            if dispatch is None:
                request.error = WITHHELD.get(request.tool_name) or f"Unknown tool: {request.tool_name}"
                logger.warning("No dispatch for tool %r", request.tool_name)
                return

            cmd_type, payload_builder = dispatch

            # 2. Build payload from tool input
            payload = payload_builder(request.tool_input)

            # 3. Create SynapseCommand
            from synapse.core.protocol import SynapseCommand
            command = SynapseCommand(
                type=cmd_type,
                id=f"panel-{request.tool_name}-{int(time.time() * 1000)}",
                payload=payload,
            )

            # 4. Get handler (lazy init)
            handler = self._get_handler()
            if handler is None:
                detail = getattr(self, "_handler_error", None) or "unknown import error"
                request.error = (
                    "SynapseHandler could not be loaded ({}). This is a panel "
                    "import/setup error, not a Houdini connection problem.".format(detail)
                )
                return

            # 5. Dispatch (through bridge if available, direct otherwise).
            # TASK 2: time the inline run so heavy ops are visible in telemetry
            # and a single slow op (>PANEL_INLINE_SLOW_MS) names itself in the log.
            _t0 = time.perf_counter()
            try:
                from synapse.panel.bridge_adapter import (
                    execute_through_bridge, is_read_only, execute_farm_control, is_farm_control,
                )
                from synapse.core.undo_record import panel_call

                def through_bridge():
                    # Set where the call runs: a context doesn't cross to the main thread.
                    with panel_call():
                        return execute_through_bridge(request.tool_name, handler, command)

                if is_farm_control(request.tool_name):
                    with panel_call():
                        response = execute_farm_control(request.tool_name, handler, command)
                elif not is_read_only(request.tool_name):
                    # MARSHAL. execute_through_bridge -> bridge.execute ->
                    # _execute_houdini calls hou.* and hou.undos.group()
                    # DIRECTLY on the calling thread, assuming it is already
                    # the main thread. When the panel dispatches from a worker
                    # (the claude_worker turn loop does), that assumption is
                    # false: hou is not thread-safe, the integrity block
                    # records main_thread_executed=False + no undo group, and
                    # every mutating tool fails its fidelity check. Observed
                    # 2026-08-03: create_node / execute_python / delete_node
                    # all refused, reads unaffected -- the exact signature.
                    #
                    # _on_main is already computed above for the preflight
                    # advisory; it was measured and never acted on. Act on it.
                    if _on_main:
                        response = through_bridge()
                    else:
                        from synapse.server.main_thread import run_on_main
                        from synapse.core.timeouts import timeout_for
                        from synapse.host.memory_loop import observe_operation
                        response = observe_operation(cmd_type, payload, lambda: run_on_main(
                            through_bridge,
                            timeout=timeout_for(request.tool_name), label=request.tool_name,
                        ), response=True)
                else:
                    response = handler.handle(command)
            except ImportError as _marshal_exc:
                from synapse.core.farm_contract import is_farm_control
                if is_farm_control(request.tool_name):
                    request.error = "Render admission is unavailable. No job command was sent."
                    return
                # Unmarshalled fallback -- announce it rather than degrading in
                # silence (the silence is what made this bug unreadable at the
                # seat). Outside Houdini this is expected dual-mode behaviour.
                try:
                    import hou  # noqa: F401
                    logger.error(
                        "MAIN-THREAD MARSHAL UNAVAILABLE -- dispatching %r on "
                        "the calling thread. hou.* is not thread-safe; "
                        "mutating tools will record main_thread_executed=False. "
                        "Cause: %s: %s",
                        request.tool_name, type(_marshal_exc).__name__,
                        _marshal_exc,
                    )
                except Exception:
                    pass
                response = handler.handle(command)
            finally:
                _elapsed_ms = (time.perf_counter() - _t0) * 1000.0
                _record_panel_inline(request.tool_name, _elapsed_ms,
                                     on_main=_on_main)
                if _elapsed_ms >= PANEL_INLINE_SLOW_MS:
                    # The label must discriminate. The previous single string
                    # claimed "on the main thread ... Qt loop stalled this
                    # long" for BOTH paths, so every off-main dispatch read as
                    # a freeze contribution. FREEZE_FORENSICS_20260731 §2 names
                    # this as the follow-on defect that corrupted that run's
                    # forensics and would corrupt the next one.
                    if _on_main:
                        logger.warning(
                            "Inline tool %r ran %.0fms on the main thread "
                            "(Qt loop stalled this long; slow threshold %.0fms)",
                            request.tool_name, _elapsed_ms, PANEL_INLINE_SLOW_MS,
                        )
                    else:
                        logger.warning(
                            "Off-main tool %r ran %.0fms on a worker thread "
                            "(Qt loop NOT stalled; slow threshold %.0fms)",
                            request.tool_name, _elapsed_ms, PANEL_INLINE_SLOW_MS,
                        )

            # 6. Transfer result
            if response.success:
                request.result = response.data
            else:
                request.error = response.error or "Tool execution failed"
                # A failed response's payload is where a handler puts the
                # machine-readable receipt (the parm-write record). Discarding
                # it here left the fallback with a sentence and no evidence.
                request.failure = response.data

        except Exception as exc:
            logger.exception(
                "Unhandled exception executing tool %r", request.tool_name
            )
            request.error = f"Exception: {exc}"
            # The exception itself may carry a receipt (failure_receipt reads
            # ``.receipt`` and ``.outcome``); keep it for the consumer.
            request.failure = exc

    # ------------------------------------------------------------------
    # Off-main entrypoint (the bridge-DOWN fallback the worker now uses)
    # ------------------------------------------------------------------

    def execute_tool_off_main(self, request: ToolRequest) -> None:
        """Run :meth:`_dispatch` in the CALLER's thread, then signal ``done``.

        No main-thread affinity is assumed — this must be safe to call from a
        daemon thread the worker spawns. It deliberately skips the
        ``preflight_warning`` Qt emit (the signal's QObject may not live on the
        main thread here; the thread-safe ``logger.warning`` inside
        ``_preflight`` still fires). The synchronous ``execute_tool`` slot
        contract is preserved unchanged for tests / direct callers.

        The load-bearing difference from the slot path: because the caller is
        NOT the main thread, ``run_on_main`` calls inside ``handler.handle``
        resolve to the DEFERRED path (``hdefereval.executeDeferred`` + per-tool
        timeout, interleaved with UI events) instead of Fast path 2 inline. The
        main thread is freed for node selection / viewport / the 1s FreezeChain
        heartbeat — which is the whole point of the fix. No handler, undo,
        consent, or integrity logic is touched here; only the threading context
        of the dispatch changes.
        """
        try:
            from synapse.core.request_scope import asking
            from synapse.core.scene_tie import SceneLeft
            try:
                with asking(request.tool_name, request.tool_input) as request.tool_input:
                    self._dispatch(request, emit_preflight=False)
            except SceneLeft as exc:
                request.error, request.failure = str(exc), exc
        finally:
            # ALWAYS signal done -- the worker thread is blocking on this.
            # Idempotent: a late set after the worker's wait() times out is
            # harmless (the worker has already recorded its timeout error and
            # will not double-dispatch).
            request.done.set()


# ---------------------------------------------------------------------------
# MCP dispatch helper (for worker threads)
# ---------------------------------------------------------------------------

def try_mcp_tool_call(
    tool_name: str, arguments: dict
) -> Optional[dict]:
    """Try dispatching a tool call through the local MCP endpoint.

    Safe to call from any thread (worker threads, background threads).
    NOT safe to call from the main thread (will deadlock with hdefereval).

    Returns:
        Result dict on success, None if MCP is unavailable.

    Raises:
        RuntimeError: A tool error or an uncertain outcome after possible
            dispatch. Only an explicit no-request-sent failure permits fallback.
    """
    from synapse.core.manual_history import STOP, includes_history
    if includes_history(tool_name, arguments):
        raise RuntimeError(STOP)  # no fallback or request to an older server
    if not _mcp_client.available:
        return None
    try:
        return _mcp_client.call_tool(tool_name, arguments)
    except MCPUnavailable:
        return None
    except TimeoutError as exc:
        # socket.timeout — MUST precede the OSError catch (it's a subclass).
        raise MCPOutcomeUnknown(
            "Tool {!r} timed out client-side but may STILL be running inside "
            "Houdini — do not retry; check the scene/cook state first. ({})".format(
                tool_name, exc or "socket timeout")
        ) from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise MCPOutcomeUnknown(
            "The tool outcome is unconfirmed. It may STILL be running inside "
            "Houdini or may have finished. Do not retry; check the scene/cook state first."
        ) from exc
