"""
Synapse hwebserver Adapter

Native C++ WebSocket server using Houdini's built-in hwebserver module.
Uses Houdini's native socket transport instead of Python websockets. Houdini
schedules WebSocket coroutines on its asyncio loop; opt-in memory LOOP commands
await a worker so their sidecar I/O cannot capture the UI thread.

Usage (inside Houdini):
    from synapse.server.hwebserver_adapter import start_hwebserver, stop_hwebserver
    start_hwebserver(port=9999)

Architecture:
    Claude Desktop  <-[stdio/JSON-RPC]->  mcp_server.py  <-[WebSocket]->  hwebserver (C++)
                                                                            |
                                                                         SynapseWS.receive()
                                                                            |
                                                                         SynapseHandler.handle()
                                                                            |
                                                                         hou module
"""

import json
import logging
import os
import threading
from typing import Dict, Optional

# Fast JSON — orjson if available, stdlib fallback
try:
    import orjson
    def _dumps(obj):
        return orjson.dumps(obj, option=orjson.OPT_SORT_KEYS).decode()
except ImportError:
    def _dumps(obj):
        return json.dumps(obj, sort_keys=True)

logger = logging.getLogger("synapse.hwebserver")

try:
    import hwebserver
    HWEBSERVER_AVAILABLE = True
except ImportError:
    HWEBSERVER_AVAILABLE = False

try:
    import hou
except ImportError:
    hou = None

from ..core.protocol import (
    SynapseCommand,
    SynapseResponse,
    PROTOCOL_VERSION,
)
from ..core.outcomes import is_service_failure
from .auth import (get_auth_key, authenticate, validate_origin, header_value,
                   AUTH_COMMAND_TYPE, AUTH_REQUIRED_TYPE)
from .bind_posture import (enforce_bind_posture, hwebserver_settings,
                           resolve_listen_address)
from .handlers import SynapseHandler, _READ_ONLY_COMMANDS
from ..core.farm_contract import FARM_CONTROL_COMMANDS, FARM_READ_COMMANDS
from ..mcp.read_only_mode import refusal_for_command as _read_only_refusal_for_command
from ..mcp.read_only_mode import tool_for_command as _read_only_tool_for_command
from .resilience import RateLimiter, BackpressureController, CircuitBreaker
from ..session.tracker import get_bridge
from .bridge_endpoint import publish_endpoint, clear_endpoint


# =============================================================================
# HWEBSERVER WEBSOCKET HANDLER
# =============================================================================

# Module-level state (hwebserver decorators require module-level class defs)
_handler: Optional[SynapseHandler] = None
_rate_limiter: Optional[RateLimiter] = None
_backpressure: Optional[BackpressureController] = None
_metrics_aggregator = None  # live MetricsAggregator (Sprint E) — None until start
# F3 (2026-08-14) — the freeze-relief breaker. Constructed AT STARTUP here and
# REGISTERED with the process-wide FreezeChain (register_transport_breaker) so
# a sustained-freeze escalation has something to open on the live transport.
# The FreezeChain's never-construct invariant is honored: freeze_chain only
# READS this; construction happens here, at startup, never in the freeze
# handler. It opens through explicit force_open/reset (the freeze escalation +
# recovery), through its timeout → half-open probe cycle, and — R-015
# (BRAINSTEM-7) — through consecutive SERVICE-ERROR responses, classified by
# the outcome code the handler attached (SynapseServiceError -> tool.failed, a
# main-thread timeout -> transport.timeout), never by the error text. A user
# error ("Couldn't find a node") carries no service code and is not counted,
# exactly as core/errors.py says. Read-only commands keep the F3 bypass below.
_circuit_breaker: Optional[CircuitBreaker] = None
_client_counter = 0
_client_lock = threading.Lock()
_client_sessions: Dict[int, str] = {}  # counter -> session_id
_running = False
_port = 0
# SIDEFXCTO-1 (R-011): the address this transport asked hwebserver to bind.
# None until start; kept separate from _port so Doctor can assert the posture
# in-process rather than inferring it from the discovery sidecar.
_bound_address: Optional[str] = None


def _get_handler() -> SynapseHandler:
    global _handler
    if _handler is None:
        _handler = SynapseHandler()
    return _handler


def _service_failure(response) -> bool:
    """True when a failed handler response names a SERVICE-level failure (R-015).

    The handler is the only seam that sees the exception type, so it puts that
    type's classification on the failed response's data as an outcome
    (``handlers._failure_receipt_data``: SynapseServiceError -> tool.failed, a
    main-thread timeout -> transport.timeout). This reads that code and never
    the error text — "node not found" and "Houdini is down" are told apart by
    class, not by matching words.
    """
    data = getattr(response, "data", None)
    outcome = data.get("outcome") if isinstance(data, dict) else None
    return is_service_failure(outcome)


def _preflight_refusal_for(connection, command) -> Optional[Dict]:
    """The outcome refusing a command the Level 1 preflight stops, or None (R-5).

    The connection keeps the flag (``preflight_due``): its first change is checked, and again
    after a retryable or unrecoverable outcome. See server/preflight_gate.py.
    """
    from .preflight_gate import admit

    return admit(connection, _read_only_tool_for_command(command.type),
                 getattr(command, "client_version", None))


def _preflight_note_for(connection, response) -> None:
    """After a command: a retryable or unrecoverable outcome makes the next change check again."""
    from .preflight_gate import note, response_outcome

    note(connection, response_outcome(response))


def _next_client_id() -> str:
    global _client_counter
    with _client_lock:
        _client_counter += 1
        return f"client_{PROTOCOL_VERSION}_{_client_counter:05d}"


if HWEBSERVER_AVAILABLE:
    @hwebserver.webSocket("/synapse")
    class SynapseWS(hwebserver.WebSocket):
        """
        Native Houdini WebSocket handler for Synapse protocol.

        Handles the same SynapseCommand/SynapseResponse JSON wire format
        as the Python websockets server, using Houdini's C++ transport and its
        asyncio integration. Short HOM operations retain host main-thread dispatch.
        """

        async def connect(self, req):
            """Accept WebSocket upgrade — lightweight, no context loading."""
            # Origin validation (DNS rebinding protection)
            origin = ""
            try:
                origin = header_value(req.headers(), "Origin", "")
            except (AttributeError, TypeError):
                pass
            deploy_mode = os.environ.get("SYNAPSE_DEPLOY_MODE", "local")
            if not validate_origin(origin, deploy_mode=deploy_mode):
                logger.warning("Rejected WebSocket from origin: %s", origin)
                await self.close(4003, "Origin not allowed")
                return

            self._client_id = _next_client_id()
            self._session_id = None
            # The peer address, for the roleless halt/stop record only.
            from synapse.server.panel_identity import safe_request_peer
            self._peer = safe_request_peer(req)
            self._ws_id = _client_counter
            self._authenticated = False
            await self.accept()

            # Send auth_required if key is configured
            auth_key = get_auth_key()
            if auth_key is not None:
                await self.send(json.dumps({
                    "type": AUTH_REQUIRED_TYPE,
                    "message": "Authentication required",
                    "protocol_version": PROTOCOL_VERSION,
                }, sort_keys=True), is_binary=False)
                self._auth_key = auth_key
            else:
                self._authenticated = True
                self._auth_key = None

            logger.info("Client connected: %s", self._client_id)

        async def receive(self, text_data=None, bytes_data=None):
            """Handle incoming SynapseCommand message."""
            if text_data is None:
                # A UTF-8 binary frame carries the same JSON. mcp_server.py up to
                # v5.104.0 sends its authenticate message as bytes (orjson), and
                # dropping that frame left every key-holding client waiting 5 s
                # for an auth reply that never came (seat, 2026-11-22). Decoding
                # happens BEFORE the auth gate, so it cannot skip auth.
                if bytes_data is None:
                    return
                try:
                    text_data = bytes(bytes_data).decode("utf-8")
                except (UnicodeDecodeError, TypeError, ValueError):
                    logger.warning("Dropped a non-UTF-8 binary frame from %s", self._client_id)
                    return

            # Auth handshake (first message when key is configured)
            if not self._authenticated and self._auth_key:
                try:
                    msg = json.loads(text_data)
                    token = msg.get("payload", {}).get("key", "")
                    if msg.get("type") == AUTH_COMMAND_TYPE and authenticate(token, self._auth_key):
                        self._authenticated = True
                        await self.send(json.dumps({
                            "type": "auth_success",
                            "success": True,
                            "protocol_version": PROTOCOL_VERSION,
                        }, sort_keys=True), is_binary=False)
                        logger.info("Client authenticated: %s", self._client_id)
                        return
                    else:
                        await self.send(json.dumps({
                            "type": "auth_failed",
                            "success": False,
                            "error": "Invalid API key",
                            "protocol_version": PROTOCOL_VERSION,
                        }, sort_keys=True), is_binary=False)
                        logger.warning("Auth failed for client %s", self._client_id)
                        await self.close()
                        return
                except json.JSONDecodeError:
                    await self.close()
                    return

            # Heartbeat fast path (raw-substring — skip SynapseCommand.from_json).
            # Heartbeats are the highest-frequency message (3045/sample); short-
            # circuit on the literal substring BEFORE the full protocol parse.
            # Mirrors websocket.py:_handle_message. Behavior identical to the
            # post-parse heartbeat branch below — just an earlier exit.
            if '"heartbeat"' in text_data[:80]:
                try:
                    raw = json.loads(text_data)
                    if raw.get("type") == "heartbeat":
                        await self.send(_dumps({
                            "id": raw.get("id", ""),
                            "success": True,
                            "data": {"pong": True},
                            "sequence": raw.get("sequence", 0),
                            "protocol_version": PROTOCOL_VERSION,
                        }), is_binary=False)
                        return
                except (json.JSONDecodeError, KeyError):
                    pass  # Fall through to normal parsing

            command = None  # set once parsed, so an error reply can carry its id
            try:
                command = SynapseCommand.from_json(text_data)

                # Heartbeat fast path (orjson bypass — skip protocol overhead)
                if command.type == "heartbeat":
                    await self.send(_dumps({
                        "id": command.id,
                        "success": True,
                        "data": {"pong": True},
                        "sequence": command.sequence,
                        "protocol_version": PROTOCOL_VERSION,
                    }), is_binary=False)
                    return

                # This transport authenticates a shared key and has no user session.
                from synapse.server.rbac import rbac_refusal
                refusal = rbac_refusal(None, command.type, command.payload)
                if refusal is not None:
                    from ..core.outcomes import info as _outcome

                    await self.send(SynapseResponse(
                        id=command.id,
                        success=False,
                        error=refusal,
                        data={"outcome": _outcome("policy.rbac", refusal).to_dict()},
                        sequence=command.sequence,
                    ).to_json(), is_binary=False)
                    return
                # A halt or stop from this roleless transport is open by design;
                # record the peer and the time.
                from synapse.server.rbac import record_roleless_kill_switch
                record_roleless_kill_switch(
                    command.type, None, getattr(self, "_peer", None), "synapse-ws")

                # Ping/health bypass rate limiting
                if command.type in ("ping", "get_health"):
                    handler = _get_handler()
                    response = handler.handle(command)
                    await self.send(response.to_json(), is_binary=False)
                    return

                # Rate limiting (if enabled)
                if _rate_limiter and command.type != "farm_cancel":
                    allowed, info = _rate_limiter.acquire(self._client_id)
                    if not allowed:
                        busy = SynapseResponse(
                            id=command.id,
                            success=False,
                            error=f"Rate limited: {info.get('reason')}",
                            data={"retry_after": info.get("retry_after", 1.0)},
                            sequence=command.sequence
                        )
                        _preflight_note_for(self, busy)
                        await self.send(busy.to_json(), is_binary=False)
                        return

                # F3 breaker gate (2026-08-14): while the transport breaker is
                # open — a sustained main-thread freeze, or (R-015) a run of
                # service-error responses — fast-fail NEW mutating commands
                # instead of queueing them behind a dead service. The answer is
                # retryable (server.busy on the wire, which is what the
                # retry_after data maps to) and nothing is dispatched.
                # Read-only commands bypass (their whole job is observability
                # during a freeze — same bypass as the websocket path).
                if (_circuit_breaker is not None and command.type not in _READ_ONLY_COMMANDS
                        and command.type != "farm_cancel"):
                    can_exec, cb_info = _circuit_breaker.can_execute()
                    if not can_exec:
                        paused = SynapseResponse(
                            id=command.id,
                            success=False,
                            error=("Synapse paused commands temporarily to recover "
                                   "from errors — try again shortly"),
                            data={"retry_after": cb_info.get("retry_after", 30.0),
                                  "state": cb_info.get("state", "open")},
                            sequence=command.sequence
                        )
                        _preflight_note_for(self, paused)
                        await self.send(paused.to_json(), is_binary=False)
                        return

                # BP12 item 12: SYNAPSE_MCP_READ_ONLY fences external clients to the
                # tools that are read-only under both gating sets. A command that is
                # not a tool (authenticate, heartbeat, ping ...) passes.
                refusal = _read_only_refusal_for_command(command.type)
                if refusal:
                    await self.send(SynapseResponse(
                        id=command.id,
                        success=False,
                        error=refusal,
                        data={"read_only_mode": True},
                        sequence=command.sequence
                    ).to_json(), is_binary=False)
                    return

                # Level 1, R-5: the preflight gate. Before this connection's first change, and
                # again after a retryable or unrecoverable outcome, one 250 ms hop checks that
                # Houdini can take a change, and the stdio bridge's SYNAPSE version is compared
                # with Houdini's. A refused change is never sent. Reads and stops pass.
                refused = _preflight_refusal_for(self, command)
                if refused is not None:
                    await self.send(SynapseResponse(
                        id=command.id,
                        success=False,
                        error=refused["message"],
                        data={"outcome": refused},
                        sequence=command.sequence
                    ).to_json(), is_binary=False)
                    return

                # Lazy session creation
                if (self._session_id is None
                        and command.type not in FARM_CONTROL_COMMANDS | FARM_READ_COMMANDS):
                    bridge = get_bridge()
                    self._session_id = bridge.start_session(self._client_id)
                    _get_handler().set_session_id(self._session_id)
                    _client_sessions[self._ws_id] = self._session_id

                # hwebserver may invoke this coroutine on Houdini's UI loop.
                # Only the opt-in LOOP paths need sidecar work: await a worker
                # here so the handler can marshal short owner/HOM operations
                # back to main without blocking the UI on ledger subprocesses.
                handler = _get_handler()
                if command.type in FARM_CONTROL_COMMANDS:
                    from synapse.panel.bridge_adapter import execute_farm_control
                    response = execute_farm_control("synapse_" + command.type, handler, command)
                else:
                    from ..host.memory_loop import enabled, OBSERVED_COMMANDS
                    if enabled() and command.type in OBSERVED_COMMANDS | {"context", "engram_context"}:
                        import asyncio
                        response = await asyncio.to_thread(handler.handle, command)
                    else:
                        response = handler.handle(command)
                # F3: record successes so a HALF_OPEN breaker (post-timeout
                # probe cycle) can close again after the main thread recovers.
                # R-015 (BRAINSTEM-7): a service-level failure is recorded too,
                # classified by the outcome code the handler attached to the
                # response (SynapseServiceError -> tool.failed, a main-thread
                # timeout -> transport.timeout) — never by the error text. A
                # user error ("Couldn't find a node") attaches no service code
                # and leaves the breaker alone, as core/errors.py says it must.
                # Read-only commands keep the F3 bypass.
                if (_circuit_breaker is not None and response is not None
                        and command.type not in _READ_ONLY_COMMANDS):
                    if response.success:
                        _circuit_breaker.record_success()
                    elif _service_failure(response):
                        _circuit_breaker.record_failure()
                _preflight_note_for(self, response)
                await self.send(response.to_json(), is_binary=False)

            except json.JSONDecodeError as e:
                from ..core.outcomes import info as _outcome

                await self.send(SynapseResponse(
                    id="unknown",
                    success=False,
                    error=f"Invalid JSON: {e}",
                    data={"outcome": _outcome("request.invalid", str(e)).to_dict()},
                ).to_json(), is_binary=False)
            except Exception as e:
                from ..core.outcomes import info as _outcome

                # BRAINSTEM-5: a main-thread timeout means the call may STILL be
                # running. Unknown outcome, check the scene; never a definite
                # failure that invites a blind retry. Resolved from the LIVE
                # main_thread module, as run_on_main does, so a reload cannot
                # split the class identity.
                from .main_thread import MainThreadTimeout as _LiveMainThreadTimeout
                if isinstance(e, _LiveMainThreadTimeout):
                    if _circuit_breaker is not None:
                        _circuit_breaker.record_failure()
                    code = ("transport.read_retry"
                            if getattr(command, "type", "") in _READ_ONLY_COMMANDS
                            else "transport.timeout")
                    await self.send(SynapseResponse(
                        id=getattr(command, "id", None) or "unknown",
                        success=False,
                        error=str(e),
                        data={"outcome": _outcome(code, str(e)).to_dict()},
                    ).to_json(), is_binary=False)
                    return

                # H-3: reply under the request's own id. A client matches
                # replies by id; "unknown" is discarded and the caller waits
                # out its whole timeout instead of seeing this error.
                await self.send(SynapseResponse(
                    id=getattr(command, "id", None) or "unknown",
                    success=False,
                    error=str(e),
                    data={"outcome": _outcome("tool.internal", str(e)).to_dict()},
                ).to_json(), is_binary=False)

        async def disconnect(self, code):
            """Clean up session on disconnect."""
            if self._session_id:
                try:
                    bridge = get_bridge()
                    summary = bridge.end_session(self._session_id)
                    if summary:
                        logger.info("Session summary:\n%s", summary)
                except Exception:
                    pass

            _client_sessions.pop(getattr(self, '_ws_id', None), None)  # type: ignore[arg-type]

            if _rate_limiter:
                _rate_limiter.remove_client(self._client_id)

            logger.info("Client disconnected: %s", self._client_id)


# =============================================================================
# PUBLIC API
# =============================================================================

def start_hwebserver(port: int = 9999, enable_rate_limiter: bool = True,
                     bind_address: Optional[str] = None):
    """
    Start the Synapse hwebserver.

    Call this once from Houdini's Python Shell or a startup script.
    In graphical mode, runs non-blocking alongside the UI.

    Args:
        port: Port to listen on (default: 9999 — unchanged)
        enable_rate_limiter: Enable request rate limiting
        bind_address: Explicit listen address. Defaults to the posture
            resolution: ``127.0.0.1`` in local mode, the any-address in a
            studio mode. A non-loopback address is refused when no
            authentication key is configured (SIDEFXCTO-1 / R-011).
    """
    # M3-C: durable log + telemetry flush. Idempotent; never raises.
    from ..core.logfile import ensure_file_logging
    from .telemetry_dump import start_periodic_flush
    ensure_file_logging()
    start_periodic_flush()

    global _rate_limiter, _backpressure, _running, _handler, _port, _bound_address
    global _metrics_aggregator, _circuit_breaker

    if _running:
        logger.info("Already running")
        return

    # SIDEFXCTO-1 (R-011): resolve and enforce the listen posture BEFORE
    # anything is constructed or bound. Local mode is loopback-only; a
    # non-loopback bind is an explicit opt-in and always requires a key, so a
    # misconfigured seat exits here with the fix in the message instead of
    # exposing execute_python to the LAN.
    listen_address = bind_address or resolve_listen_address()
    enforce_bind_posture(listen_address, get_auth_key())

    if not HWEBSERVER_AVAILABLE:
        raise ImportError("hwebserver not available — must run inside Houdini")

    # Initialize handler
    _handler = SynapseHandler()

    # Optional rate limiter (no circuit breaker — hwebserver IS Houdini)
    if enable_rate_limiter:
        _rate_limiter = RateLimiter()
        _backpressure = BackpressureController()

    # F3 (2026-08-14) — the transport breaker the FreezeChain's escalation opens
    # on a sustained freeze. hwebserver shipped with NO resilience layer, so all
    # five on-disk freeze dumps read "No live SynapseServer breaker to open
    # (hwebserver transport has no resilience layer)" and the escalation acted on
    # nothing. Construct it HERE, at transport startup, and REGISTER it with the
    # freeze chain — the chain reads it, never constructs it (its never-construct
    # invariant is intact). Best-effort: a registration failure must not block
    # the transport from starting (the breaker would just be un-escalatable,
    # which is the pre-F3 status quo, not a new failure mode).
    try:
        _circuit_breaker = CircuitBreaker(name="hwebserver-transport")
        from . import freeze_chain as _fc
        _fc.register_transport_breaker(_circuit_breaker)
    except Exception:
        logger.debug("Freeze-chain breaker registration failed (best-effort)",
                     exc_info=True)
        _circuit_breaker = None

    # Live metrics aggregator (Sprint E). The legacy websocket.py builds + feeds
    # one; this dominant hwebserver path never did, so telemetry always stamped
    # live_metrics_latest_absent. Mirror websocket.py: construct, wire it to the
    # handler via the same set_metrics_aggregator hook, and START its collection
    # loop so .latest() returns real snapshots (it is FED, not empty). Best-effort
    # — a metrics failure must never block the transport from starting.
    try:
        from .live_metrics import MetricsAggregator
        _metrics_aggregator = MetricsAggregator()
        _handler.set_metrics_aggregator(_metrics_aggregator)
        _metrics_aggregator.start()
    except Exception:
        logger.debug("Metrics aggregator init failed (best-effort)", exc_info=True)
        _metrics_aggregator = None

    # Start native server — non-blocking in GUI, blocking in hython.
    # FINDING 3: the metrics daemon is already .start()ed above, but _running is
    # only set True AFTER run() returns. If run() raises, _running stays False,
    # so a retry slips past the `if _running: return` guard and constructs a
    # SECOND aggregator — orphaning the first. Tear the started aggregator down
    # before re-raising so the failure path leaves no leaked daemon thread.
    try:
        hwebserver.run(
            port=port,
            debug=False,
            in_background=True,
            max_num_threads=4,
            # SIDEFXCTO-1 (R-011): without ADDRESS, hwebserver binds the
            # any-address (0.0.0.0) whatever the docs say. H22 reads these
            # per-port settings through setSettingsForPort ('main' port) and
            # ADDRESS / ALLOWED_HOSTS are the vendor-documented keys.
            settings=hwebserver_settings(listen_address, port),
        )
    except Exception:
        if _metrics_aggregator is not None:
            try:
                _metrics_aggregator.stop()
            except Exception:
                logger.debug(
                    "Metrics aggregator cleanup failed after hwebserver startup failure",
                    exc_info=True,
                )
            _metrics_aggregator = None
        # Clear the rest of the half-started state too, else stop_hwebserver()
        # (which returns early while _running is False) can never reclaim it and
        # a retry inherits stale handler/limiter/backpressure objects.
        _handler = None
        _rate_limiter = None
        _backpressure = None
        # F3: unhook the breaker registered above, else the freeze chain would
        # open a breaker for a transport that never came up.
        try:
            from . import freeze_chain as _fc
            _fc.unregister_transport_breaker(_circuit_breaker)
        except Exception:
            pass
        _circuit_breaker = None
        raise

    _running = True
    _port = port
    _bound_address = listen_address
    _hook_quit()
    if hou is not None:
        from ..touched import capture
        capture.watch(hou)

    # Publish the real bound port to the discoverable sidecar so clients can
    # find us. hwebserver binds the requested port (no failover), so _port is
    # the real port once run() returns without raising. A concrete address is
    # published as-is; an any-address cannot be dialled, so "localhost" is
    # published instead (the studio client supplies its own reachable host).
    # Best-effort.
    publish_host = ("localhost" if not listen_address
                    or listen_address in ("0.0.0.0", "::") else listen_address)
    try:
        publish_endpoint(
            publish_host, _port, pid=os.getpid(), protocol=PROTOCOL_VERSION,
        )
    except Exception:
        pass

    logger.info("Running on ws://%s:%s/synapse", publish_host, port)
    logger.info("Listen posture: ADDRESS=%s (auth %s)", listen_address,
                "on" if get_auth_key() is not None else "off")
    logger.info("Native C++ server -- no watchdog; freeze-chain breaker registered")


_quit_hooked = False


def _on_hip_event(event_type):
    """Stop the server when Houdini announces it is quitting.

    5.105.2: Houdini 22.0.400 crashed on exit (signal 11 in _haio.pyd, called
    from _hwebserver on a web-server thread while NET_WebServer::handleExit ran
    inside UT_Exit) when this server was still up. Ten crash logs on the
    owner's seat in two days carry that stack. BeforeQuit arrives before that
    teardown, so the server is shut down first.
    """
    try:
        if hou is not None and event_type == hou.hipFileEventType.BeforeQuit:
            logger.info("Houdini is quitting: stopping the server first")
            stop_hwebserver()
    except Exception:  # noqa: BLE001 -- never block Houdini's own exit
        logger.debug("quit hook failed", exc_info=True)


def _hook_quit():
    """Register :func:`_on_hip_event` once. Best-effort; no hou, no hook."""
    global _quit_hooked
    if _quit_hooked or hou is None:
        return
    try:
        hou.hipFile.addEventCallback(_on_hip_event)
        _quit_hooked = True
    except Exception:  # noqa: BLE001
        logger.debug("quit hook not registered", exc_info=True)


def _unhook_quit():
    global _quit_hooked
    if not _quit_hooked:
        return
    try:
        hou.hipFile.removeEventCallback(_on_hip_event)
    except Exception:  # noqa: BLE001
        logger.debug("quit hook not removed", exc_info=True)
    _quit_hooked = False


def stop_hwebserver():
    """Stop the Synapse hwebserver."""
    global _running, _handler, _rate_limiter, _backpressure, _metrics_aggregator
    global _circuit_breaker, _bound_address

    if not _running:
        return

    _unhook_quit()

    # F3: unhook the transport breaker first — a stopped transport must not
    # leave the freeze chain holding a breaker for a server that is gone.
    try:
        from . import freeze_chain as _fc
        _fc.unregister_transport_breaker(_circuit_breaker)
    except Exception:
        pass
    _circuit_breaker = None

    # Stop the live metrics collector (best-effort — never block shutdown).
    if _metrics_aggregator is not None:
        try:
            _metrics_aggregator.stop()
        except Exception:
            pass
        _metrics_aggregator = None

    try:
        hwebserver.requestShutdown()
    except Exception:
        pass

    # Remove our discoverable endpoint sidecar (only if it's ours).
    try:
        clear_endpoint(os.getpid())
    except Exception:
        pass

    _running = False
    _bound_address = None
    _handler = None
    _rate_limiter = None
    _backpressure = None
    _client_sessions.clear()
    logger.info("Stopped")


def is_running() -> bool:
    """Check if hwebserver is running."""
    return _running


def get_listen_address() -> Optional[str]:
    """The address this transport asked hwebserver to bind (None until start).

    Doctor reads this to assert loopback-only local mode without inferring the
    bind from a discovery file or a port scan alone (SIDEFXCTO-1 / R-011).
    """
    return _bound_address


def get_health() -> Dict:
    """Get health status for the hwebserver backend."""
    health = {
        "backend": "hwebserver",
        "running": _running,
        "port": _port,
        "address": _bound_address,
        "clients": len(_client_sessions),
        "rate_limiter": _rate_limiter is not None,
    }
    # F3: surface breaker state + the last WS-path halt so a recovering panel's
    # normal health read can see (and say) what happened while the UI was frozen.
    health["circuit_breaker"] = (
        _circuit_breaker.state.value if _circuit_breaker is not None else None
    )
    try:
        from .emergency_live import last_live_halt_report
        halt = last_live_halt_report()
        health["last_emergency_halt"] = (
            {"reason": halt.get("emergency_reason"),
             "timestamp": halt.get("emergency_timestamp"),
             "holder": halt.get("main_thread_holder")}
            if halt is not None else None
        )
    except Exception:
        health["last_emergency_halt"] = None
    return health
