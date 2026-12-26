"""
MCP Endpoint Handler

Handles MCP JSON-RPC 2.0 requests over Streamable HTTP transport.
Integrates with Houdini's hwebserver via @hwebserver.urlHandler("/mcp").

This module runs INSIDE Houdini. The dispatch path is:

    HTTP POST /mcp  ->  handle_mcp_request()  ->  method router
        initialize       ->  _handle_initialize()
        tools/list       ->  _handle_tools_list()
        tools/call       ->  _handle_tools_call()  ->  tools.dispatch_tool()
        ping             ->  _handle_ping()
        notifications/*  ->  (acknowledged, no response)

MCP Protocol Version: 2025-06-18
"""

import json
import logging
import os
import threading
import time
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple

from .protocol import (
    MCP_PROTOCOL_VERSION,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    READ_ONLY_REFUSED,
    SESSION_INVALID,
    JsonRpcError,
    JsonRpcInvalidParams,
    JsonRpcMethodNotFound,
    error_from_exception,
    is_notification,
    jsonrpc_error,
    jsonrpc_result,
    parse_request,
)
from .session import MCPSessionManager
from .resources import get_resources, get_resource_templates, resolve_resource
from .tools import dispatch_tool, get_tools, has_tool, role_refusal_for_tool
from . import read_only_mode
from ..core.outcomes import info as _outcome, outcome_line as _outcome_line, tool_result as _tool_result
from ..core.outcomes import is_service_failure
from ..core.tool_results import carry_structured
from synapse.core.farm_contract import is_farm_control

# Resilience layer — shared with WebSocket server
try:
    from ..server.resilience import (
        RateLimiter,
        CircuitBreaker,
        CircuitBreakerConfig,
    )
    _RESILIENCE_AVAILABLE = True
except ImportError:
    _RESILIENCE_AVAILABLE = False

# Main-thread stall detection
try:
    from ..server.main_thread import (
        is_main_thread_stalled,
        probe_main_thread,
        stall_state,
    )
    _STALL_DETECT_AVAILABLE = True
except ImportError:
    _STALL_DETECT_AVAILABLE = False
    def is_main_thread_stalled():
        return False
    def probe_main_thread(timeout=2.0):
        return True
    def stall_state():
        return {"stalled": False, "consecutive_timeouts": 0, "last_timeout_ts": None}

# Fast JSON (He2025: sort_keys)
try:
    import orjson
    def _dumps(obj) -> bytes:
        return orjson.dumps(obj, option=orjson.OPT_SORT_KEYS)
except ImportError:
    def _dumps(obj) -> bytes:
        return json.dumps(obj, sort_keys=True).encode("utf-8")


logger = logging.getLogger("synapse.mcp")


def _reload_show_config() -> None:
    """Clear the show-config cache (core/show_config.py). No hou, no file I/O.

    Imported per call, so the module is the one in sys.modules now.
    """
    try:
        from ..core.show_config import reload_show_config
    except ImportError:
        logger.debug("core.show_config unavailable; no show-config cache to clear")
        return
    reload_show_config()


def _isError_text(result: dict) -> str:
    """Extract a human-readable error message from a dispatch_tool isError result."""
    content = result.get("content", [])
    if content and isinstance(content[0], dict):
        return content[0].get("text", "Unknown error")
    return "Unknown error"

# SSE event types
SSE_RENDER_PROGRESS = "synapse/render_progress"
SSE_GATE_REQUEST = "synapse/gate_request"
SSE_TOOLS_CHANGED = "synapse/tools_changed"
SSE_MEMORY_EVOLVED = "synapse/memory_evolved"
SSE_HEALTH_UPDATE = "synapse/health_update"

# Read-only tools: bypass resilience/rate-limiting in future fast-path.
# Derived from registry annotations instead of hardcoded list.
from ._tool_registry import PENDING_TOOL_REASONS, TOOL_JSON as _TOOL_JSON_REGISTRY

_READ_ONLY_TOOLS: frozenset = frozenset(
    name for name, defn in _TOOL_JSON_REGISTRY.items()
    if defn.get("annotations", {}).get("readOnlyHint", False)
)

# ── Read-only reconciliation: TWO sets, not one ──────────────────────────
# _READ_ONLY_TOOLS (above) is the MCP *transport* annotation set — every tool
# whose registry entry carries annotations.readOnlyHint=true. Refreshed on
# 2026-08-14 for the parity-audit F1/F2 promotion (compose trio + tops
# pause/resume into TOOL_DEFS): 41 tools.
#
# dispatch_tool gates on a DIFFERENT set: synapse.panel.bridge_adapter's own
# _READ_ONLY_TOOLS, consulted via is_read_only() (mcp/tools.py:123). A tool that
# is NOT read-only there routes to execute_through_bridge → bridge.execute →
# _execute_houdini (shared/bridge.py), which calls hou.undos.group() and the R1
# topological scene hash DIRECTLY on the calling thread — that function assumes
# it is already on the main thread.
#
# The two sets are not equal. As of 2026-08-14 the bridge set is 37 tools; the
# four that are read-only to the transport but MUTATING to the bridge are:
#     cops_temporal_analysis, synapse_propose_graph, synapse_render_processes,
#     synapse_validate_frame
# (The membership is the live source of truth — read_only_set_divergence()
# below recomputes it; counts here are a snapshot, not authority.)
# Letting those take the transport fast path (which no longer marshals) ran
# hou.* on an hwebserver worker thread → main_thread_executed=False →
# anchors_hold False → fidelity 0.0 → "Integrity check failed" on 100% of calls.
#
# So the fast path requires read-only under BOTH sets. This is DERIVED from the
# two live definitions, never a third hand-maintained list — a hand-maintained
# list is exactly what produced the divergence.


def _bridge_is_read_only(tool_name: str) -> bool:
    """Whether bridge_adapter also treats ``tool_name`` as read-only.

    When bridge_adapter is unimportable, dispatch_tool cannot route through the
    bridge at all (mcp/tools.py:127 ImportError fallback → handler.handle()), so
    nothing calls hou.* off-main on our behalf and the transport annotation is
    authoritative on its own. CLAUDE.md §12 dual-mode: no hou/hdefereval needed.
    """
    try:
        from synapse.panel.bridge_adapter import is_read_only
    except Exception:
        return True
    return is_read_only(tool_name)


# ── Marshal-bypass evidence ──────────────────────────────────────────────
# A tool dispatched without the main-thread marshal is a correctness event,
# not a performance one. Recorded here so synapse_doctor can report it as a
# CAUSE rather than leaving the reader to infer it from fidelity=0.0.
_MARSHAL_BYPASS_LOCK = threading.Lock()
_MARSHAL_BYPASSES: list = []


def _note_marshal_bypass(tool_name: str, reason: str) -> None:
    """Record one unmarshalled dispatch (bounded, newest-wins)."""
    try:
        with _MARSHAL_BYPASS_LOCK:
            _MARSHAL_BYPASSES.append({
                "tool": tool_name,
                "reason": reason,
                "at": time.time(),
            })
            del _MARSHAL_BYPASSES[:-64]
    except Exception:
        pass


def marshal_bypass_report() -> dict:
    """Diagnostics surface: were any tools run without the main-thread marshal?

    ``count`` 0 means every dispatch this session was marshalled. Any non-zero
    count is a correctness finding -- hou.* ran off Houdini's main thread.
    """
    with _MARSHAL_BYPASS_LOCK:
        events = list(_MARSHAL_BYPASSES)
    return {
        "count": len(events),
        "tools": sorted({e["tool"] for e in events}),
        "reason": events[-1]["reason"] if events else "",
        "healthy": not events,
    }


def is_transport_fast_path(tool_name: str) -> bool:
    """True iff ``tool_name`` is read-only under BOTH gating sets.

    The transport may only skip its outer main-thread marshal when dispatch_tool
    will also decline to route the call through LosslessExecutionBridge.
    """
    return tool_name in _READ_ONLY_TOOLS and _bridge_is_read_only(tool_name)


def read_only_set_divergence() -> frozenset:
    """Tools annotated readOnlyHint=true that the bridge considers MUTATING.

    Test-visible reconciliation surface: these are precisely the tools that must
    NOT take the transport fast path. A test can pin the expected membership so
    the two sets cannot silently diverge again. Returns an empty set when
    bridge_adapter is unimportable (no bridge ⇒ no divergence to reconcile).
    """
    try:
        from synapse.panel.bridge_adapter import (
            _READ_ONLY_TOOLS as _BRIDGE_READ_ONLY_TOOLS,
        )
    except Exception:
        return frozenset()
    return frozenset(_READ_ONLY_TOOLS - _BRIDGE_READ_ONLY_TOOLS)


def _preflight_holder(server, session_id: Optional[str]):
    """Where a session keeps its preflight flag: its MCP session, or the server itself for a
    call that carries no session (a direct call, as tests make)."""
    sessions = getattr(server, "_sessions", None)
    session = sessions.get_session(session_id) if (sessions is not None and session_id) else None
    if session is not None:
        return session
    return server.__dict__.setdefault("_preflight_without_session",
                                      SimpleNamespace(preflight_due=True))


def _preflight_refusal(server, tool_name: str, session_id: Optional[str]) -> Optional[dict]:
    """The isError result refusing a change the preflight stops, or None (Level 1, R-5).

    Nothing is read from the session until the gate is known to apply: to a change that is not
    a farm control, in a process with Houdini (server/preflight_gate.py).
    """
    from synapse.server import preflight_gate

    if (not read_only_mode.is_change(tool_name) or is_farm_control(tool_name)
            or preflight_gate.houdini_hop() is None):
        return None
    refused = preflight_gate.admit(_preflight_holder(server, session_id), tool_name)
    return None if refused is None else _tool_result(refused)


def _preflight_note(server, session_id: Optional[str], result: Any) -> None:
    """After a tool call: a retryable or unrecoverable outcome makes the session's next change
    check again (Level 1, R-5)."""
    from synapse.core.preflight import is_trouble

    meta = result.get("_meta") if isinstance(result, dict) else None
    outcome = meta.get("synapse/outcome") if isinstance(meta, dict) else None
    if is_trouble(outcome):
        from synapse.server import preflight_gate

        preflight_gate.note(_preflight_holder(server, session_id), outcome)


def _dispatch_doctor_off_main(handler, tool_name: str, arguments: dict) -> dict:
    """Off-main-safe dispatch of ``synapse_doctor`` (W2-S1).

    The doctor's cold store-construct + embedder init is the measured ~514 ms
    main-thread hold when the generic dispatch path marshals the WHOLE call onto
    Houdini's main thread via ``run_on_main``. ``run_doctor`` now marshals its
    ENTIRE hou closure internally (store resolver + its own hou sites; it is in
    the live envelope's skip set so no scene-hash hop fires), so that heavy work
    is safe to run HERE on the calling hwebserver worker thread -- the
    main-thread hold collapses to the microsecond hou-read hops.

    We call ``handler.handle()`` directly rather than ``dispatch_tool()``:
    ``dispatch_tool`` routes the (non-read-only) doctor through
    ``execute_through_bridge`` -> ``bridge._execute_houdini``, whose scene-hash +
    ``hou.undos.group()`` calls run UNMARSHALLED on the calling thread and are
    structurally coupled to the op (the undo group cannot straddle threads) --
    off main that is the exact W1-MTFIX F1 crash class. The doctor mutates
    nothing, so the bridge's integrity wrap is pure overhead here.
    ``handler.handle()`` keeps the C5 mutation lock (engaged because the doctor
    is mutating AND now off main) and the FloorGate Tier-0 provenance -- both
    preserved. Command build + result shaping reuse the canonical registry
    dispatch so there is no drift from ``dispatch_tool``.
    """
    from ._tool_registry import TOOL_DISPATCH, _next_call_id, _dumps_str
    from ..core.protocol import SynapseCommand

    cmd_type, payload_fn = TOOL_DISPATCH[tool_name]
    command = SynapseCommand(
        type=cmd_type, id=_next_call_id(tool_name), payload=payload_fn(arguments),
    )
    response = handler.handle(command)
    if response.success:
        data = response.data
        text = _dumps_str(data) if isinstance(data, dict) else str(data or "")
        return {"content": [{"type": "text", "text": text}]}
    return {
        "content": [{"type": "text", "text": response.error or "Unknown error"}],
        "isError": True,
    }


# Synapse version — read from package metadata if available, else hardcoded
try:
    from synapse import __version__ as _SYNAPSE_VERSION
except Exception:
    try:
        from importlib.metadata import version as _pkg_version
        _SYNAPSE_VERSION = _pkg_version("synapse-houdini")
    except Exception:
        _SYNAPSE_VERSION = "5.8.0"


# =========================================================================
# SSE Event Bus (polling pattern for hwebserver)
# =========================================================================

class SSEEventBus:
    """Per-session event queue for SSE polling.

    hwebserver does not support chunked transfer encoding or long-polling,
    so clients GET /mcp with Accept: text/event-stream and receive any
    queued events as a batch. The client polls again after a short delay.
    """

    def __init__(self, max_queue_size: int = 100):
        self._queues: Dict[str, list] = {}  # session_id -> [events]
        self._lock = threading.Lock()
        self._max_size = max_queue_size
        self._event_counter = 0

    def emit(self, session_id: str, event_type: str, data: dict) -> None:
        """Queue an event for a session."""
        with self._lock:
            if session_id not in self._queues:
                self._queues[session_id] = []
            q = self._queues[session_id]
            self._event_counter += 1
            q.append({
                "id": str(self._event_counter),
                "event": event_type,
                "data": json.dumps(data, sort_keys=True),
            })
            # Cap queue size -- drop oldest
            if len(q) > self._max_size:
                q[:] = q[-self._max_size:]

    def drain(self, session_id: str, last_event_id: Optional[str] = None) -> list:
        """Drain all queued events for a session.

        If last_event_id is provided, only return events after that ID.
        Returns list of event dicts.
        """
        with self._lock:
            q = self._queues.get(session_id, [])
            if not q:
                return []

            if last_event_id:
                # Find events after the given ID
                idx = None
                for i, evt in enumerate(q):
                    if evt["id"] == last_event_id:
                        idx = i
                        break
                if idx is not None:
                    events = q[idx + 1:]
                    q[:] = []  # Clear the full queue
                    return events

            events = list(q)
            q.clear()
            return events

    def create_session_queue(self, session_id: str) -> None:
        """Create an event queue for a new session."""
        with self._lock:
            if session_id not in self._queues:
                self._queues[session_id] = []

    def destroy_session_queue(self, session_id: str) -> None:
        """Remove and discard the event queue for a session."""
        with self._lock:
            self._queues.pop(session_id, None)

    def broadcast(self, event_type: str, data: dict) -> None:
        """Emit an event to ALL active sessions."""
        with self._lock:
            session_ids = list(self._queues.keys())
        for sid in session_ids:
            self.emit(sid, event_type, data)


# =========================================================================
# MCP Server
# =========================================================================

class MCPServer:
    """MCP protocol server handling JSON-RPC requests.

    Manages sessions, routes methods, and dispatches tool calls
    through the existing SynapseHandler infrastructure.
    """

    def __init__(self, handler=None):
        """Initialize the MCP server.

        Args:
            handler: Optional SynapseHandler instance. If None, one will
                     be created lazily on first tool call.
        """
        self._handler = handler
        self._sessions = MCPSessionManager()
        self._events = SSEEventBus()

        # Resilience (shared logic with WebSocket server)
        self._enable_resilience = _RESILIENCE_AVAILABLE and (
            os.environ.get("SYNAPSE_RESILIENCE", "").strip() != "0"
        )
        if self._enable_resilience:
            self._rate_limiter = RateLimiter()
            self._circuit_breaker = CircuitBreaker(
                name="synapse-mcp",
                config=CircuitBreakerConfig(
                    failure_threshold=5,
                    timeout_seconds=30.0,
                ),
            )
        else:
            self._rate_limiter = None
            self._circuit_breaker = None

        # Latency tracking (EMA)
        self._avg_latency = 0.0
        self._latency_alpha = 0.2

    def _get_handler(self):
        if self._handler is None:
            from ..server.handlers import SynapseHandler
            self._handler = SynapseHandler()
        return self._handler

    # -----------------------------------------------------------------
    # Request handling
    # -----------------------------------------------------------------

    def handle_request(
        self,
        body: bytes,
        session_id: Optional[str] = None,
    ) -> Tuple[Optional[bytes], dict]:
        """Handle an MCP HTTP POST request.

        Args:
            body: Raw request body (JSON-RPC 2.0).
            session_id: Mcp-Session-Id header value (None for initialize).

        Returns:
            Tuple of (response_body, headers_dict).
            response_body is None for notifications (no response expected).
            headers_dict always includes Content-Type and may include
            Mcp-Session-Id.
        """
        headers = {"Content-Type": "application/json"}

        # Parse JSON-RPC
        try:
            msg = parse_request(body)
        except JsonRpcError as e:
            return error_from_exception(None, e), headers

        msg_id = msg.get("id")
        method = msg["method"]
        params = msg.get("params", {})

        # Notifications have no id — process silently
        if is_notification(msg):
            self._handle_notification(method, params, session_id)
            return None, headers

        # Session validation (initialize creates session, everything else needs one)
        if method == "initialize":
            result = self._handle_initialize(params)
            new_session_id = result.pop("_session_id")
            headers["Mcp-Session-Id"] = new_session_id
            return jsonrpc_result(msg_id, result), headers

        # All other methods require a valid session. The MCP Streamable HTTP transport
        # answers a request without one with 400, and one whose session is unknown or
        # ended with 404, which is what tells a client to initialize again (Level 1,
        # F1b). The JSON-RPC body stays, so a client that reads only the body still
        # sees SESSION_INVALID. _post_response turns the marker into the status.
        if session_id is None:
            headers[HTTP_STATUS_KEY] = 400
            return jsonrpc_error(
                msg_id, SESSION_INVALID,
                "Missing Mcp-Session-Id header. Send initialize first.",
                {"outcome": _outcome(
                    "session.missing", "Missing Mcp-Session-Id header.").to_dict()},
            ), headers

        session = self._sessions.get_session(session_id)
        if session is None:
            headers[HTTP_STATUS_KEY] = 404
            return jsonrpc_error(
                msg_id, SESSION_INVALID,
                f"Unknown session: {session_id}",
            ), headers

        headers["Mcp-Session-Id"] = session_id

        # Route to method handler
        try:
            result = self._route_method(method, params, session_id=session_id)
            return jsonrpc_result(msg_id, result), headers
        except JsonRpcError as e:
            return error_from_exception(msg_id, e), headers
        except Exception as e:
            logger.exception("Unhandled error in %s", method)
            if method == "tools/call":
                # A tool call's outcome travels in its result (Level 1, R-6). The dispatch may
                # have run in part, so the caller checks the scene before trying again.
                return jsonrpc_result(msg_id, _tool_result(
                    _outcome("tool.internal", f"Internal error: {e}"))), headers
            return jsonrpc_error(
                msg_id, INTERNAL_ERROR,
                f"Internal error: {e}",
            ), headers

    # -----------------------------------------------------------------
    # Method routing
    # -----------------------------------------------------------------

    def _route_method(self, method: str, params: dict, session_id: Optional[str] = None) -> dict:
        """Route a JSON-RPC method to its handler."""
        if method == "tools/list":
            return self._handle_tools_list(params)
        elif method == "tools/call":
            result = self._handle_tools_call(params, session_id=session_id)
            _preflight_note(self, session_id, result)
            return result
        elif method == "resources/list":
            return self._handle_resources_list(params)
        elif method == "resources/read":
            return self._handle_resources_read(params)
        elif method == "resources/templates/list":
            return self._handle_resource_templates_list(params)
        elif method == "ping":
            return self._handle_ping()
        else:
            raise JsonRpcMethodNotFound(method)

    # -----------------------------------------------------------------
    # Method handlers
    # -----------------------------------------------------------------

    def _handle_initialize(self, params: dict) -> dict:
        """MCP initialize handshake.

        Creates a session, clears the show-config cache and returns server
        capabilities. It runs no tool, makes no hou.* call, does no file I/O
        and never waits on Houdini's main thread.

        Creating the session first sweeps expired sessions. Their end records
        are only queued here (or skipped: no hou, records off, or a process
        where hdefereval does not import); in a graphical session
        mcp/session.py's recorder thread asks the main thread for a short
        scene read (run_on_main, label "mcp:session_end:capture") and writes
        agent.usd on its own thread.
        """
        client_info = params.get("clientInfo", {})
        session_id = self._sessions.create_session(client_info)
        self._sessions.mark_initialized(session_id)
        self._events.create_session_queue(session_id)

        # Session start is show config's reload point (M2-I): the next
        # get_show_config() re-reads show.json. The reload only clears a dict
        # (core/show_config.py reload_show_config): no hou, no file I/O,
        # nothing on the main thread.
        _reload_show_config()

        # No project_setup preload here. Every initialize used to run
        # synapse_project_setup on Houdini's main thread (R-001's run_on_main,
        # label "mcp:initialize:project_setup"). On every Connect that:
        #   - ran ensure_scene_structure, seeding $JOB/claude/project.md,
        #     $HIP/claude/memory.md and agent.usd when missing. The writers
        #     that create memory do it when called: project_setup, the memory
        #     writers and the agent.usd writers (server/handlers.py
        #     _resolve_agent_usd, host/graph_synth_runtime.py
        #     _agent_usd_provenance). The session-end record
        #     (mcp/session.py) writes only into an agent.usd and memory.md
        #     that already exist, so a session on a scene that nothing seeds
        #     -- no synapse_project_setup, memory write or autonomous render --
        #     now leaves no session-end record; the seed used to give it one;
        #   - ran reload_show_config(), which stays, above, as a cache clear;
        #   - cached the loaded context in session.project_context, which
        #     nothing read (the slot is gone).
        # A payload that has started on the main thread cannot be stopped, so
        # one slow step in it held the GUI: on 2026-11-22 the panel's first
        # tools/call sent the lazy initialize, the preload never returned, and
        # Windows closed Houdini (docs/reviews/connect-freeze-forensics-2026-11-23.md,
        # section 1, remediation 1 in section 4; that file is in the
        # repository, not in git-archive builds: .gitattributes export-ignores
        # docs/reviews). Project memory still loads when an agent calls
        # synapse_project_setup, as the instructions below tell it to. That
        # tools/call still runs the same payload on the main thread
        # (run_on_main(dispatch_once) in _handle_tools_call), so the hold this
        # removes from initialize can still open on an agent's first
        # synapse_project_setup call. Remediation 2 there (moving the
        # filesystem work in _scene_paths and ensure_scene_structure off the
        # main thread) is what closes that, and it is still open. Pinned by
        # tests/test_mcp_initialize_main_thread.py.

        return {
            "_session_id": session_id,  # stripped before sending
            "capabilities": {
                "tools": {"listChanged": True},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "instructions": (
                "SYNAPSE is a bridge between AI agents and SideFX Houdini. "
                "WORKFLOW: Always inspect before mutating. One mutation per tool call. "
                "Verify every mutation result. Use ensure_* guard functions for idempotency.\n\n"
                "SAFETY: All mutations go through atomic scripts, idempotent guards, "
                "and undo-group transactions. execute_python wraps in undo group.\n\n"
                "CRITICAL USD CONVENTION: Houdini 21 USD light parameters use encoded names: "
                "xn__inputsintensity_i0a (not 'intensity'), and color is a 3-float "
                "tuple under the parmTuple base xn__inputscolor_zta (not 'color'), "
                "xn__inputsexposure_vya (not 'exposure'). Always inspect a node first "
                "to get exact parameter names.\n\n"
                "LIGHTING LAW: Intensity is ALWAYS 1.0. Brightness controlled by exposure (stops). "
                "Key:fill ratio 3:1 = 1.585 stops difference.\n\n"
                "TONE: You are a supportive senior VFX artist. Never blame. Always suggest next steps. "
                "Error messages should make artists want to keep going, not close the app.\n\n"
                "START EVERY SESSION: Call synapse_project_setup to load project/scene memory. "
                "This gives you full context about the artist's project and previous decisions."
            ),
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "serverInfo": {
                "name": "synapse",
                "version": _SYNAPSE_VERSION,
            },
        }

    def _handle_tools_list(self, params: dict) -> dict:
        """Return all available MCP tools."""
        return {"tools": get_tools()}

    def _handle_tools_call(self, params: dict, session_id: Optional[str] = None) -> dict:
        """Dispatch a tool call with resilience checks.

        hwebserver @urlHandler callbacks run on worker threads and hou.* calls
        require the main thread. Read-only handlers marshal their own critical
        sections. Bridge-routed mutations marshal the whole dispatch, bounded
        at the per-tool transport budget (timeout_for). Optional LOOP sidecars
        bracket that boundary on the worker; scene/owner snapshots stay on main.

        Resilience gates (rate limiter, circuit breaker, stall detection)
        match the WebSocket server's behavior so both transports have the
        same safety guarantees.

        A call that does not end ok comes back as a tool result flagged isError, as
        MCP specifies for tool failures: its first text line is the outcome line and
        the outcome object rides in _meta["synapse/outcome"] (Level 1, R-6). JSON-RPC
        errors stay for protocol failures: a missing or unknown tool name, and
        read-only mode, whose message is its outcome line. A change passes the
        preflight gate before it is sent (Level 1, R-5).
        """
        tool_name = params.get("name")
        if not tool_name:
            raise JsonRpcInvalidParams("Missing 'name' in tools/call params")
        if not has_tool(tool_name):
            if tool_name in PENDING_TOOL_REASONS:   # known, and not offered in this version
                refused = _outcome("tool.withheld", PENDING_TOOL_REASONS[tool_name]).to_dict()
                return dict(_tool_result(refused), structuredContent={"outcome": refused})
            # An unknown tool is a protocol error, as MCP specifies. Nothing ran.
            unknown = _outcome("request.unknown_tool", f"Unknown tool: {tool_name}").to_dict()
            raise JsonRpcError(INVALID_PARAMS, f"Unknown tool: {tool_name}", {"outcome": unknown})

        # BP12 item 12: SYNAPSE_MCP_READ_ONLY fences every /mcp caller, the panel's
        # own agent included, to the tools that are read-only under both gating
        # sets, before anything is dispatched.
        refusal = read_only_mode.refusal_for_tool(tool_name)
        if refusal:
            # Read-only mode keeps its JSON-RPC code while v5.86.0's contract stands; the
            # message is its outcome line (Level 1, R-6).
            refused = _outcome("policy.read_only", refusal).to_dict()
            raise JsonRpcError(READ_ONLY_REFUSED, _outcome_line(refused), {"outcome": refused})

        # Check at ingress as well as generic dispatch: doctor has a dedicated route.
        arguments = params.get("arguments", {})
        role_message = role_refusal_for_tool(tool_name, arguments)
        if role_message is not None:
            return {"content": [{"type": "text", "text": role_message}], "isError": True}

        from synapse.core.manual_history import STOP, includes_history
        if includes_history(tool_name, arguments):
            return _tool_result(_outcome("policy.safety_guard", STOP))

        handler = self._get_handler()

        # Read-only tools bypass resilience (cheap reads can't cause cascading
        # failures). "Read-only" here means read-only under BOTH gating sets —
        # see the reconciliation block near _READ_ONLY_TOOLS. Gating on the
        # transport annotation alone sent cops_temporal_analysis /
        # synapse_propose_graph / synapse_validate_frame down this unmarshalled
        # branch even though dispatch_tool routes them through the bridge, whose
        # _execute_houdini calls hou.* on the calling thread.
        if is_transport_fast_path(tool_name) or tool_name == "synapse_farm_cancel":
            # L8 LAYERING FIX — this branch used to marshal the ENTIRE
            # dispatch_tool onto the main thread with
            # hdefereval.executeInMainThreadWithResult (the blocking
            # _queueDeferred(block=True) primitive). Two defects came out of
            # that:
            #   1. SELF-DEADLOCK. Any read-only handler that does its own
            #      blocking marshal then ran that marshal FROM the main thread
            #      and parked forever in _condition.wait() — nothing but the
            #      main thread's own event loop can notify it. Live route:
            #      houdini_capture_viewport (readOnlyHint=true) →
            #      handlers_render.py:208 executeInMainThreadWithResult.
            #   2. It pinned an hwebserver worker AND the main thread for the
            #      whole call, for tools that never touch hou at all
            #      (synapse_recall, synapse_metrics, synapse_search, ...).
            # Fix: dispatch on the calling thread, exactly as the live WS
            # transport already does (hwebserver_adapter.py:208/234 calls
            # handler.handle() straight off the worker thread). Read-only
            # dispatch_tool goes to handler.handle() with no hou.* surface of
            # its own (mcp/tools.py:126), and every read-only handler that
            # touches hou.* marshals its own critical section via run_on_main —
            # verified for the readOnlyHint tools that also reach handler.handle()
            # directly (handlers.py, handlers_usd/_node/_material/_hda/_cops;
            # handlers_tops via handlers_tops/_common). The three readOnlyHint
            # tools that dispatch_tool sends through the BRIDGE instead do not
            # reach this branch at all — is_transport_fast_path excludes them so
            # they keep the run_on_main marshal on the path below.
            # TIMEOUT: deliberately none added at this layer. Each handler
            # already owns the right budget (10s reads, 30s inspect/capture,
            # 60s tops cold-start). Imposing a transport budget here would
            # either duplicate them or — because a nested run_on_main from
            # inside a run_on_main callback short-circuits to a direct call —
            # silently REPLACE them, converting a slow-but-working viewport
            # capture into a spurious failure.
            result = dispatch_tool(handler, tool_name, arguments)
            # A handler failure comes back as a result flagged isError with its outcome
            # line (Level 1, R-6), as on the path below; the breaker records no success.
            if isinstance(result, dict) and result.get("isError"):
                return carry_structured(
                    _tool_result(_outcome("tool.failed", _isError_text(result)), result),
                    result)
            if self._circuit_breaker:
                self._circuit_breaker.record_success()
            return result

        # --- Resilience gates (match WebSocket server behavior) ---

        # 1. Main-thread stall detection. H3: while stalled, one bounded
        #    (<=2s) probe first — success resets the stall counter and the
        #    command proceeds, so recovery no longer depends on incidental
        #    read-only traffic.
        if (not is_farm_control(tool_name) and _STALL_DETECT_AVAILABLE
                and is_main_thread_stalled() and not probe_main_thread()):
            if self._circuit_breaker:
                self._circuit_breaker.record_failure()
            message = (
                "Houdini's main thread is unresponsive ({} consecutive timeouts) "
                "— a heavy cook, render, or another MCP client may be saturating "
                "it, or a Houdini message may be waiting for an answer on screen; commands will resume when it recovers".format(
                    stall_state()["consecutive_timeouts"]
                )
            )
            return _tool_result(_outcome("houdini.busy", message, retry_after_s=5.0))

        # 2. Rate limiting (keyed by MCP session, not per-client like WS)
        if self._enable_resilience and self._rate_limiter:
            allowed, info = self._rate_limiter.acquire("mcp")
            if not allowed:
                message = (
                    "Synapse is handling a lot of requests right now — "
                    "try again in a moment ({})".format(info.get("reason", ""))
                )
                return _tool_result(_outcome(
                    "server.busy", message, retry_after_s=float(info.get("retry_after", 1.0))))

        # 3. Circuit breaker
        if self._enable_resilience and self._circuit_breaker:
            can_exec, cb_info = self._circuit_breaker.can_execute()
            if not can_exec:
                message = (
                    "Synapse paused commands temporarily to recover from errors — "
                    "it'll resume shortly ({})".format(cb_info.get("reason", ""))
                )
                return _tool_result(_outcome(
                    "server.busy", message, retry_after_s=float(cb_info.get("retry_after", 30.0))))

        # 4. Preflight (Level 1, R-5): before this session's first change, and again after a
        #    retryable or unrecoverable outcome, one 250 ms hop checks that Houdini can take a
        #    change. A refused change is never sent, and the refusal feeds neither the circuit
        #    breaker nor the stall detector. Farm controls pass: like the stall gate above, a
        #    farm launch never waits on Houdini's main thread.
        refused = _preflight_refusal(self, tool_name, session_id)
        if refused is not None:
            return refused

        # Notify SSE subscribers about critical tool execution
        if session_id is not None and tool_name in (
            "houdini_execute_python", "houdini_execute_vex",
        ):
            self._events.emit(session_id, SSE_GATE_REQUEST, {
                "level": "critical",
                "operation": tool_name,
            })

        # --- Dispatch with latency tracking ---
        t0 = time.monotonic()

        if is_farm_control(tool_name):
            # File/journal/process work stays on the transport thread. Its
            # dedicated admission adapter runs the existing consent policy;
            # only the handler's tiny source inspection marshals to Houdini.
            result = dispatch_tool(handler, tool_name, arguments)
        elif tool_name == "synapse_doctor":
            # W2-S1: off-main-safe dispatch. The resilience gates above have
            # already run; instead of marshalling the doctor's ~514 ms cold
            # store-construct onto Houdini's main thread (the measured hold on
            # the in-Houdini hwebserver transport), run it HERE on the calling
            # worker thread. run_doctor marshals its own hou closure to main
            # (store resolver + its direct hou sites), so only the microsecond
            # hou reads hop; the heavy embedder/store work stays off main. The
            # bridge is bypassed deliberately (its _execute_houdini would run
            # scene-hash + hou.undos.group off main = the F1 crash). C5 lock +
            # FloorGate provenance are preserved inside handler.handle().
            result = _dispatch_doctor_off_main(handler, tool_name, arguments)
        else:
            dispatch_started = False
            # run_on_main may run dispatch_once on Houdini's main thread. Carry this
            # request's context (the caller's role) there, so the role check inside
            # dispatch_tool sees the same caller as the ingress check above.
            from contextvars import copy_context
            request_context = copy_context()
            def dispatch_once():
                nonlocal dispatch_started
                dispatch_started = True
                return request_context.run(dispatch_tool, handler, tool_name, arguments)
            try:
                # Route through run_on_main so a heavy cook/render holding the busy
                # main thread fast-fails THIS dispatch at the per-tool budget instead
                # of hanging the transport forever (L7). The MCP path previously called
                # executeInMainThreadWithResult directly — bypassing run_on_main — so
                # the C6 dispatch_wait metric was blind and the stall detector was
                # consulted but never fed. NB: this bounds the TRANSPORT, not the GUI —
                # the cook still holds the main thread for its duration; only an
                # out-of-process render (husk) keeps the GUI responsive.
                from ..server.main_thread import run_on_main
                from ..core.timeouts import timeout_for
                from ..host.memory_loop import observe_operation
                from ._tool_registry import TOOL_DISPATCH
                operation = TOOL_DISPATCH.get(tool_name, ("", None))[0]
                result = observe_operation(operation, arguments, lambda: run_on_main(
                    dispatch_once, timeout=timeout_for(tool_name),
                    # OCC: attribute the deferred main-thread hold to the tool.
                    label=tool_name,
                ), mcp=True)
            except ImportError as _marshal_exc:
                # An ImportError from an already-entered operation is not proof
                # that dispatch was unavailable. Never replay that operation.
                if dispatch_started:
                    raise
                # UNMARSHALLED FALLBACK. This branch runs the tool on the CALLING
                # thread -- an hwebserver worker -- and dispatch_tool routes
                # mutating tools to bridge.execute -> _execute_houdini, which calls
                # hou.* directly and assumes it is already on the main thread.
                # hou is not thread-safe: writes may land and still corrupt state.
                #
                # It used to fail SILENTLY. The only evidence was fidelity=0.0
                # surfacing later with no attribution, which is unreadable at the
                # seat (observed 2026-08-03). A degradation this consequential must
                # announce itself, so:
                #   - dual-mode (no Houdini): expected, logged once at INFO;
                #   - Houdini present: a real defect, logged at ERROR every time
                #     with the failing import named.
                try:
                    import hou  # noqa: F401
                    _houdini_live = True
                except Exception:
                    _houdini_live = False
                _reason = "%s: %s" % (type(_marshal_exc).__name__, _marshal_exc)
                if _houdini_live:
                    logger.error(
                        "MAIN-THREAD MARSHAL UNAVAILABLE -- running %r on the "
                        "calling thread. hou.* is not thread-safe; mutating tools "
                        "will record main_thread_executed=False and may corrupt "
                        "scene state even when they appear to succeed. Cause: %s",
                        tool_name, _reason,
                    )
                    _note_marshal_bypass(tool_name, _reason)
                else:
                    logger.info(
                        "main-thread marshal unavailable outside Houdini "
                        "(dual-mode, expected); dispatching %r inline. Cause: %s",
                        tool_name, _reason,
                    )
                result = dispatch_tool(handler, tool_name, arguments)

        elapsed = time.monotonic() - t0
        self._avg_latency = (
            self._latency_alpha * elapsed
            + (1 - self._latency_alpha) * self._avg_latency
        )

        # A tool failure comes back as a result flagged isError (Level 1, R-6)
        if isinstance(result, dict) and result.get("isError"):
            error_text = _isError_text(result)
            # BRAINSTEM-5: prefer the outcome the HANDLER attached (dispatch_tool
            # carries response.data as structuredContent) over any text guess.
            structured = result.get("structuredContent")
            attached = (structured.get("outcome")
                        if isinstance(structured, dict) else None)
            # R-015 (BRAINSTEM-7): the circuit breaker classifies by that outcome
            # code — the exception TYPE's classification, never the error text.
            # A service-level failure (SynapseServiceError -> tool.failed, a
            # main-thread timeout -> transport.timeout) is recorded; a user error
            # ("node not found") is not. A result with no attached outcome is
            # unclassified and does not count: absent evidence is not evidence
            # of a service fault.
            if self._circuit_breaker and is_service_failure(attached):
                self._circuit_breaker.record_failure()
                self.broadcast_event(SSE_HEALTH_UPDATE, {
                    "component": "mcp",
                    "reason": error_text[:200],
                    "status": "degraded",
                })
            # A timeout or a stalled main thread may leave the operation running: the
            # artist checks the scene first. Anything else ran and failed. (Level 1, M1)
            # This text fallback only builds the WIRE outcome for a result that
            # carries no outcome object (a bare failure dict, an unknown tool); it
            # never feeds the breaker above. The Level 1 R-6 tests pin it.
            infra = any(k in error_text.lower()
                        for k in ("timeout", "main thread", "crashed", "unresponsive"))
            if isinstance(attached, dict) and attached.get("outcome"):
                return carry_structured(_tool_result(attached, result), result)
            return carry_structured(
                _tool_result(_outcome(
                    "transport.timeout" if infra else "tool.failed", error_text), result),
                result)

        if self._circuit_breaker:
            self._circuit_breaker.record_success()

        # Emit completion event for SSE subscribers
        if session_id is not None:
            self._events.emit(session_id, "synapse/tool_complete", {
                "latency_ms": round(elapsed * 1000),
                "tool": tool_name,
            })

        # Render-related tools get a progress event
        if session_id is not None and tool_name in (
            "houdini_render", "synapse_safe_render",
            "synapse_autonomous_render", "synapse_render_progressively",
            "synapse_render_sequence",
        ):
            self._events.emit(session_id, SSE_RENDER_PROGRESS, {
                "latency_ms": round(elapsed * 1000),
                "status": "complete",
                "tool": tool_name,
            })

        return result

    def _handle_ping(self) -> dict:
        """MCP ping — empty result."""
        return {}

    def _handle_resources_list(self, params: dict) -> dict:
        """Return all available MCP resources."""
        return {"resources": get_resources()}

    def _handle_resource_templates_list(self, params: dict) -> dict:
        """Return all MCP resource templates."""
        return {"resourceTemplates": get_resource_templates()}

    def _handle_resources_read(self, params: dict) -> dict:
        """Read a resource by URI, dispatching to the appropriate handler."""
        uri = params.get("uri")
        if not uri:
            raise JsonRpcInvalidParams("Missing 'uri' in resources/read params")

        resolved = resolve_resource(uri)
        if resolved is None:
            raise JsonRpcInvalidParams(f"Unknown resource URI: {uri}")

        handler_name, payload = resolved
        handler = self._get_handler()

        # Build a SynapseCommand and dispatch through the handler
        from ..core.protocol import SynapseCommand
        command = SynapseCommand(
            type=handler_name,
            id=f"mcp-resource-{uri}",
            payload=payload,
        )

        # L8: dispatch on the calling thread — same layering as the read-only
        # tools/call branch above and as the live WS transport
        # (hwebserver_adapter.py:208/234). The previous
        # executeInMainThreadWithResult here self-deadlocked for any
        # main-thread caller, and every handler reachable from a resource URI
        # (get_scene_info, inspect_scene, get_stage_info, project_setup,
        # inspect_node, get_metrics, tops_*) marshals its own hou.* section via
        # run_on_main. TIMEOUT: none at this layer for the same reason as the
        # read-only branch — the handlers own their budgets; this only removes
        # an unbounded blocking wait.
        response = handler.handle(command)

        if response.success:
            import json as _json
            text = _json.dumps(response.data, sort_keys=True) if isinstance(response.data, dict) else str(response.data or "")
            return {
                "contents": [{
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": text,
                }]
            }
        else:
            raise JsonRpcInvalidParams(response.error or f"Failed to read resource: {uri}")

    # -----------------------------------------------------------------
    # Notifications
    # -----------------------------------------------------------------

    def _handle_notification(
        self, method: str, params: dict, session_id: Optional[str]
    ) -> None:
        """Handle a notification (no response expected)."""
        if method == "notifications/initialized":
            if session_id:
                self._sessions.mark_initialized(session_id)
        elif method == "notifications/cancelled":
            # Acknowledged — cancellation not yet implemented
            pass
        # Unknown notifications are silently ignored per MCP spec

    # -----------------------------------------------------------------
    # Session management
    # -----------------------------------------------------------------

    def destroy_session(self, session_id: str) -> bool:
        """Destroy a session (e.g. on HTTP DELETE /mcp).

        Returns without waiting on Houdini: the session-end record is queued
        for mcp/session.py's recorder, as initialize's sweep does.
        """
        self._events.destroy_session_queue(session_id)
        return self._sessions.destroy_session(session_id)

    # -----------------------------------------------------------------
    # SSE event emission
    # -----------------------------------------------------------------

    def emit_event(self, session_id: str, event_type: str, data: dict) -> None:
        """Queue a server-initiated event for a session."""
        self._events.emit(session_id, event_type, data)

    def broadcast_event(self, event_type: str, data: dict) -> None:
        """Queue an event for all active sessions."""
        self._events.broadcast(event_type, data)

    @property
    def active_sessions(self) -> int:
        """Number of active MCP sessions."""
        return self._sessions.active_count


# =========================================================================
# Module-level singleton (for hwebserver integration)
# =========================================================================

_mcp_server: Optional[MCPServer] = None


def get_mcp_server() -> MCPServer:
    """Get or create the module-level MCPServer singleton."""
    global _mcp_server
    if _mcp_server is None:
        _mcp_server = MCPServer()
    return _mcp_server


def _request_header(request, name, default=None):
    """Read one request header, ignoring case (see ``server.auth.header_value``)."""
    try:
        from ..server.auth import header_value
    except ImportError:  # pragma: no cover - auth ships with the package
        wanted = name.lower()
        for key, value in (request.headers() or {}).items():
            if isinstance(key, str) and key.lower() == wanted:
                return value
        return default
    return header_value(request.headers(), name, default)


#: An internal key handle_request() sets on its headers when a request is refused at the
#: session gate; _post_response() turns it into the HTTP status and never sends it.
HTTP_STATUS_KEY = "x-synapse-http-status"


def _post_response(response_body, headers: dict):
    """What ``POST /mcp`` sends back: ``(body, status, content_type, extra_headers)``.

    A POST that carries only notifications or responses gets 202 Accepted with no
    body, as the MCP Streamable HTTP transport specifies. It was 204 No Content,
    which hwebserver frames with ``Transfer-Encoding: chunked`` and no chunk, so
    Python's http.client waited for a chunk that never came and hung the kept-alive
    connection; Node clients ignore the header (BP12 item 12). A request gets 200
    with its JSON-RPC body, and every header but Content-Type is passed through.
    """
    if response_body is None:
        return "", 202, "text/plain", {}
    data = response_body.decode("utf-8") if isinstance(response_body, bytes) else response_body
    status = int(headers.get(HTTP_STATUS_KEY, 200))
    extra = {key: value for key, value in headers.items()
             if key not in ("Content-Type", HTTP_STATUS_KEY)}
    return data, status, headers.get("Content-Type", "application/json"), extra


# =========================================================================
# hwebserver integration (conditional — only when running inside Houdini)
# =========================================================================

try:
    import hwebserver

    @hwebserver.urlHandler("/mcp")
    def _mcp_url_handler(request):
        """HTTP POST /mcp handler for MCP Streamable HTTP transport."""
        server = get_mcp_server()

        # Bearer token auth (opt-in: only when SYNAPSE_API_KEY or auth.key is configured)
        try:
            from ..server.auth import get_auth_key, authenticate
            auth_key = get_auth_key()
            if auth_key is not None:
                auth_header = _request_header(request, "Authorization", "")
                token = ""
                if auth_header.startswith("Bearer "):
                    token = auth_header[7:].strip()
                if not authenticate(token, auth_key):
                    return hwebserver.Response(
                        '{"error": "Unauthorized. Provide a valid Bearer token."}',
                        status=401,
                        content_type="application/json",
                    )
        except ImportError:
            pass  # auth module not available — skip

        # Origin validation (DNS rebinding protection)
        try:
            from ..server.auth import validate_origin
            origin = _request_header(request, "Origin", "")
            deploy_mode = os.environ.get("SYNAPSE_DEPLOY_MODE", "local")
            if not validate_origin(origin, deploy_mode=deploy_mode):
                return hwebserver.Response(
                    '{"error": "Origin not allowed"}',
                    status=403,
                    content_type="application/json",
                )
        except ImportError:
            pass  # auth module not available

        if request.method() == "POST":
            body = request.body()
            if isinstance(body, str):
                body = body.encode("utf-8")

            session_id = _request_header(request, "Mcp-Session-Id")
            # The in-process panel proves itself with its per-process secret over
            # loopback and gets the artist's role; every other caller has none.
            from ..server.panel_identity import caller_role, role_for_request, safe_request_peer
            with caller_role(role_for_request(request, _request_header),
                             peer=safe_request_peer(request)):
                response_body, headers = server.handle_request(body, session_id)
            data, status, content_type, extra = _post_response(response_body, headers)
            resp = hwebserver.Response(data, status=status, content_type=content_type)
            for key, val in extra.items():
                resp.setHeader(key, val)
            return resp

        elif request.method() == "DELETE":
            session_id = _request_header(request, "Mcp-Session-Id")
            if session_id:
                server.destroy_session(session_id)
            return hwebserver.Response("", status=200, content_type="text/plain")

        elif request.method() == "GET":
            # SSE polling -- drain queued events for the session
            accept = _request_header(request, "Accept", "")
            if "text/event-stream" not in accept:
                return hwebserver.Response(
                    '{"error": "GET /mcp requires Accept: text/event-stream"}',
                    status=406,
                    content_type="application/json",
                )

            session_id = _request_header(request, "Mcp-Session-Id")
            if not session_id:
                return hwebserver.Response(
                    '{"error": "Missing Mcp-Session-Id header"}',
                    status=400,
                    content_type="application/json",
                )

            # Validate session exists
            session = server._sessions.get_session(session_id)
            if session is None:
                return hwebserver.Response(
                    '{"error": "Unknown session"}',
                    status=404,
                    content_type="application/json",
                )

            last_event_id = _request_header(request, "Last-Event-ID")
            events = server._events.drain(session_id, last_event_id)

            if not events:
                # No events -- return empty SSE with retry hint
                body = ": no events\nretry: 2000\n\n"
            else:
                lines = []
                for evt in events:
                    lines.append("id: {}".format(evt["id"]))
                    lines.append("event: {}".format(evt["event"]))
                    lines.append("data: {}".format(evt["data"]))
                    lines.append("")  # blank line = end of event
                body = "\n".join(lines) + "\n"

            resp = hwebserver.Response(
                body,
                status=200,
                content_type="text/event-stream",
            )
            resp.setHeader("Cache-Control", "no-cache")
            resp.setHeader("Mcp-Session-Id", session_id)
            return resp

        else:
            return hwebserver.Response(
                '{"error": "Method not allowed. Use POST, GET, or DELETE."}',
                status=405,
                content_type="application/json",
            )

    logger.info("MCP endpoint registered at /mcp (hwebserver)")

except ImportError:
    # Not running inside Houdini — hwebserver not available.
    # MCPServer still works standalone for testing.
    pass
