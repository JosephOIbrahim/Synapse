"""
Synapse WebSocket Server

WebSocket server for AI-Houdini communication.
Provides real-time bidirectional communication with resilience features.
"""

import logging
import os
import signal
import threading
import json
import time
from types import SimpleNamespace
from typing import Dict, Any, Optional, Set, Callable

try:
    import websockets
    from websockets.sync.server import serve as sync_serve
    WEBSOCKETS_AVAILABLE = True
except ImportError:
    WEBSOCKETS_AVAILABLE = False
    websockets = None
    sync_serve = None

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..core.protocol import (
    SynapseCommand,
    SynapseResponse,
    PROTOCOL_VERSION,
    HEARTBEAT_INTERVAL,
    COMMAND_TIMEOUT,
    MAX_PORT_RETRIES,
    PORT_RETRY_DELAY,
    _to_json_str,
)
from ..core.queue import DeterministicCommandQueue, ResponseDeliveryQueue
from .auth import get_auth_key, authenticate, hash_key_for_log, validate_origin, AUTH_COMMAND_TYPE, AUTH_REQUIRED_TYPE
from .handlers import SynapseHandler, _READ_ONLY_COMMANDS
from ..core.farm_contract import FARM_CONTROL_COMMANDS, FARM_READ_COMMANDS
from ..mcp.read_only_mode import refusal_for_command as _read_only_refusal_for_command
from ..mcp.read_only_mode import tool_for_command as _read_only_tool_for_command
from ..mcp.session import WEBSOCKET_CLIENT, schedule_session_end
from ..core.outcomes import info as _outcome
from .rbac import Role, is_kill_switch, is_rbac_enabled, rbac_refusal, record_roleless_kill_switch
from .sessions import (
    SessionManager,
    DeployConfig,
    load_deploy_config,
    load_user_directory,
    lookup_user_by_key,
    create_tls_context,
)
from ..core.audit import audit_log, AuditLevel, AuditCategory
from .resilience import (
    RateLimiter,
    CircuitBreaker,
    CircuitBreakerConfig,
    PortManager,
    Watchdog,
    BackpressureController,
    HealthMonitor,
    is_service_error,
)
from ..session.tracker import get_bridge
from .bridge_endpoint import publish_endpoint, clear_endpoint

logger = logging.getLogger("synapse.server")


def _websocket_peer(websocket):
    """The connection's peer host, for the roleless halt/stop record; None if unknown."""
    address = getattr(websocket, "remote_address", None)
    if isinstance(address, (tuple, list)) and address:
        address = address[0]
    return str(address) if address else None


# D3 — process-wide live-server registry. start() registers, stop() deregisters.
# Lets the freeze chain / host layer reach the RUNNING server (its breaker, its
# handler) without scanning gc or hard-coding who constructed it.
_live_server = None
_live_server_lock = threading.Lock()


def _register_live_server(server, only_if=None):
    """Set (or clear) the live-server handle. ``only_if`` guards stop() so an
    old instance can't deregister a newer one."""
    global _live_server
    with _live_server_lock:
        if only_if is not None and _live_server is not only_if:
            return
        _live_server = server


def get_live_server():
    """The currently-running SynapseServer instance, or None."""
    with _live_server_lock:
        return _live_server


# P3.3 — cancel-aware recv loop. ``for message in websocket:`` parks on the
# websocket iterator and a cancel cannot reach the handler mid-frame. This
# generator polls ``recv`` with a bounded timeout so a cancel event is
# checked at least every ``CANCEL_POLL_INTERVAL`` seconds. Behavior is
# identical to the plain iterator when no cancel fires: messages are yielded
# in order and the loop stops on connection close (ConnectionClosed* still
# propagates to the caller, exactly as ``for message in websocket:`` does).
CANCEL_POLL_INTERVAL = 0.1  # seconds between cancel-event checks


def _preflight_holder(server, client_id: str):
    """The per-connection flag the Level 1 preflight keeps (``preflight_due``)."""
    holders = server.__dict__.setdefault("_preflight_holders", {})
    return holders.setdefault(client_id, SimpleNamespace(preflight_due=True))


def _preflight_refusal_for(server, client_id: str, command) -> Optional[Dict[str, Any]]:
    """The outcome refusing a command the Level 1 preflight stops, or None (R-5).

    A connection's first change is checked, and again after a retryable or unrecoverable
    outcome (server/preflight_gate.py). Nothing is kept for a read, a farm control, or without
    Houdini.
    """
    from .preflight_gate import admit, houdini_hop

    tool = _read_only_tool_for_command(command.type)
    if tool is None or command.type in FARM_CONTROL_COMMANDS or houdini_hop() is None:
        return None
    return admit(_preflight_holder(server, client_id), tool, getattr(command, "client_version", None))


def _preflight_note_for(server, client_id: str, response) -> None:
    """After a command: a retryable or unrecoverable outcome makes the next change check again."""
    from ..core.preflight import is_trouble
    from .preflight_gate import note, response_outcome

    outcome = response_outcome(response)
    if is_trouble(outcome):
        note(_preflight_holder(server, client_id), outcome)


def iter_messages(websocket, cancel_event, poll_interval=CANCEL_POLL_INTERVAL):
    """Yield messages from ``websocket`` until close or ``cancel_event`` is set.

    Replaces ``for message in websocket:`` (P3.3). The plain iterator blocks
    inside the websocket's recv and cannot be interrupted mid-frame; this loop
    calls ``websocket.recv(timeout=poll_interval)`` so it wakes up regularly
    and re-checks the cancel event. When ``cancel_event`` is set, the loop
    stops promptly — it does NOT wait for the next message.

    ``ConnectionClosedOK`` / ``ConnectionClosedError`` propagate out of the
    generator (matching the plain iterator's close behavior). ``TimeoutError``
    from the bounded recv is swallowed and retried — that is the poll tick.
    """
    while not cancel_event.is_set():
        try:
            message = websocket.recv(timeout=poll_interval)
        except TimeoutError:
            # No message within the poll window — re-check cancel and retry.
            continue
        if cancel_event.is_set():
            break
        yield message


class SynapseServer:
    """
    WebSocket server for AI-Houdini communication.

    Features:
    - Real-time bidirectional communication
    - Rate limiting and backpressure
    - Circuit breaker for crash prevention
    - Automatic port failover
    - Session tracking with memory integration
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 9999,
        enable_resilience: bool = True,
        deploy_config: Optional[DeployConfig] = None,
    ):
        if not WEBSOCKETS_AVAILABLE:
            raise ImportError("websockets package required. Install with: pip install websockets")

        # SYNAPSE_RESILIENCE=0 disables resilience (for CI / testing)
        import os
        if os.environ.get("SYNAPSE_RESILIENCE", "").strip() == "0":
            enable_resilience = False

        # Deployment configuration
        self._deploy_config = deploy_config or DeployConfig()
        if self._deploy_config.mode != "local":
            host = self._deploy_config.bind
            port = self._deploy_config.port
            # Set env var so is_rbac_enabled() works
            os.environ["SYNAPSE_DEPLOY_MODE"] = self._deploy_config.mode

        self.host = host
        self.port = port
        self._actual_port = port

        # Server state
        self._server = None
        self._running = False
        self._thread: Optional[threading.Thread] = None

        # Connected clients (guarded by _clients_lock — mutated from thread pool)
        self._clients: Set = set()
        self._client_sessions: Dict[Any, str] = {}  # websocket -> session_id
        self._client_ids: Dict[Any, str] = {}  # websocket -> client_id
        self._clients_lock = threading.Lock()
        self._client_counter = 0  # monotonic counter for deterministic IDs

        # P3.3 — per-connection cancel events. Lets stop()/request_cancel()
        # interrupt a handler's recv loop mid-frame instead of parking on the
        # websocket iterator. Keyed by the websocket object handle.
        self._client_cancels: Dict[Any, threading.Event] = {}

        # Command processing
        self._command_queue = DeterministicCommandQueue()
        self._response_queue = ResponseDeliveryQueue()
        self._handler = SynapseHandler()
        # R-014 (BRAINSTEM-6): the handler owns the tiered router (constructed
        # there because both transports build their handler through it). Expose
        # that same object on the server so the metrics aggregator below
        # measures the router the synapse_router_stats tool reads — before
        # this every getattr(self, "_router") probe returned None.
        self._router = getattr(self._handler, "_router", None)

        # Multi-user sessions (studio mode only)
        self._session_manager: Optional[SessionManager] = None
        self._user_directory: Dict[str, dict] = {}
        if self._deploy_config.mode != "local":
            from pathlib import Path
            self._session_manager = SessionManager(
                session_timeout=self._deploy_config.session_timeout,
            )
            users_path = Path(self._deploy_config.users_file)
            self._user_directory = load_user_directory(users_path)

        # TLS context (VPN mode only)
        self._tls_context = None
        if self._deploy_config.tls_enabled:
            if self._deploy_config.tls_certfile and self._deploy_config.tls_keyfile:
                self._tls_context = create_tls_context(
                    self._deploy_config.tls_certfile,
                    self._deploy_config.tls_keyfile,
                )
                logger.info("TLS enabled for studio-vpn mode")

        # Resilience layer
        self._enable_resilience = enable_resilience
        if enable_resilience:
            self._rate_limiter = RateLimiter()
            self._circuit_breaker = CircuitBreaker(
                name="synapse",
                config=CircuitBreakerConfig(failure_threshold=5, timeout_seconds=30.0)
            )
            self._port_manager = PortManager(primary_port=port)
            self._watchdog = Watchdog(
                on_freeze=self._on_freeze,
                on_recover=self._on_recover
            )
            self._backpressure = BackpressureController()
            self._health_monitor = HealthMonitor(
                rate_limiter=self._rate_limiter,
                circuit_breaker=self._circuit_breaker,
                port_manager=self._port_manager,
                watchdog=self._watchdog,
                backpressure=self._backpressure
            )
        else:
            self._rate_limiter = None
            self._circuit_breaker = None
            self._port_manager = None
            self._watchdog = None
            self._backpressure = None
            self._health_monitor = None

        # Live metrics aggregator (Sprint E)
        from .live_metrics import MetricsAggregator
        self._metrics_aggregator = MetricsAggregator(
            router=getattr(self, "_router", None),
            health_monitor=self._health_monitor,
            session_manager=self._session_manager,
            server=self,
        )
        self._handler.set_metrics_aggregator(self._metrics_aggregator)

        # Latency tracking (exponential moving average)
        self._avg_latency = 0.0
        self._latency_alpha = 0.2  # EMA smoothing factor

        # Callbacks
        self._on_client_connect: Optional[Callable] = None
        self._on_client_disconnect: Optional[Callable] = None

    @property
    def actual_port(self) -> int:
        """Get the actual port the server is running on."""
        return self._actual_port

    @property
    def client_count(self) -> int:
        """Get number of connected clients."""
        return len(self._clients)

    @property
    def is_running(self) -> bool:
        """Check if server is running."""
        return self._running

    def start(self):
        """Start the WebSocket server in a background thread."""
        if self._running:
            logger.info("Already running")
            return

        self._running = True

        # D3: register as the process's live server so the freeze chain (and any
        # host-layer code) can reach the running instance without gc-scanning —
        # the recoverability gap start_hwebserver.py works around with a module
        # hard-ref. Cleared in stop().
        _register_live_server(self)

        # Register signal handlers for graceful shutdown (standalone only)
        if not HOU_AVAILABLE:
            signal.signal(signal.SIGTERM, lambda s, f: self.stop())
            signal.signal(signal.SIGINT, lambda s, f: self.stop())

        # Start watchdog
        if self._watchdog:
            self._watchdog.start()

        # Start live metrics collector
        self._metrics_aggregator.start()

        # Start server in background thread
        self._thread = threading.Thread(
            target=self._run_server,
            daemon=True,
            name="Synapse-Server"
        )
        self._thread.start()

        logger.info("Starting on %s:%s", self.host, self.port)

    def stop(self):
        """Stop the WebSocket server."""
        if not self._running:
            return

        self._running = False
        _register_live_server(None, only_if=self)  # D3: deregister (own instance only)

        # P3.3 — interrupt any handler recv loops parked mid-frame so they
        # exit promptly instead of waiting for the next client message.
        self.request_cancel_all()

        # Remove our discoverable endpoint sidecar (only if it's ours).
        # Best-effort — never let a clear failure break shutdown.
        try:
            clear_endpoint(os.getpid())
        except Exception:
            pass

        # Stop watchdog
        if self._watchdog:
            self._watchdog.stop()

        # Stop live metrics collector
        if self._metrics_aggregator:
            self._metrics_aggregator.stop()

        # Stop the sync server (this closes the listening socket)
        if self._server:
            try:
                self._server.shutdown()
            except Exception as e:
                logger.error("Shutdown error: %s", e)

        logger.info("Stopped")

    def request_cancel(self, websocket):
        """Interrupt a connected client's recv loop mid-frame (P3.3).

        Sets the per-connection cancel event that ``iter_messages`` checks
        between recv polls, so the handler exits its loop promptly instead of
        parking on the websocket iterator until the next message. No-op if the
        websocket is not currently connected.
        """
        with self._clients_lock:
            event = self._client_cancels.get(websocket)
        if event is not None:
            event.set()

    def request_cancel_all(self):
        """Interrupt every connected client's recv loop mid-frame (P3.3)."""
        with self._clients_lock:
            events = list(self._client_cancels.values())
        for event in events:
            event.set()

    def _run_server(self):
        """Run the sync WebSocket server (no asyncio — avoids Houdini's haio.py)."""
        try:
            # Try to bind to port with retries
            for attempt in range(MAX_PORT_RETRIES):
                try:
                    port_to_try = self.port if attempt == 0 else self.port + attempt
                    serve_kwargs = dict(
                        handler=self._handle_client,
                        host=self.host,
                        port=port_to_try,
                        ping_interval=None,
                        ping_timeout=None,
                    )
                    if self._tls_context:
                        serve_kwargs["ssl"] = self._tls_context
                    self._server = sync_serve(**serve_kwargs)
                    self._actual_port = port_to_try

                    if self._port_manager:
                        self._port_manager.mark_active(port_to_try)

                    # Publish the real bound port to the discoverable sidecar
                    # so clients can find us even after a :9999 failover.
                    # Best-effort — never let a publish failure break startup.
                    try:
                        publish_endpoint(
                            self.host,
                            self._actual_port,
                            pid=os.getpid(),
                            protocol=PROTOCOL_VERSION,
                        )
                    except Exception:
                        pass

                    logger.info("Running on ws://%s:%s", self.host, port_to_try)
                    break

                except OSError as e:
                    if "Address already in use" in str(e) or e.errno == 10048:
                        logger.warning("Port %s in use, trying next...", port_to_try)
                        if self._port_manager:
                            self._port_manager.mark_unhealthy(port_to_try, str(e))
                        time.sleep(PORT_RETRY_DELAY)
                    else:
                        raise

            if self._server is None:
                raise RuntimeError(f"Failed to bind to any port after {MAX_PORT_RETRIES} attempts")

            # serve_forever blocks until shutdown() is called
            self._server.serve_forever()

        except Exception as e:
            import traceback
            err_detail = traceback.format_exc()
            logger.error("Server error: %s", e)
            logger.debug("%s", err_detail)
        finally:
            self._running = False

    def _handle_client(self, websocket):
        """Handle a client connection (sync — runs in server thread pool)."""
        # Deterministic client ID (monotonic counter, not time/memory address)
        with self._clients_lock:
            self._client_counter += 1
            client_id = f"client_{PROTOCOL_VERSION}_{self._client_counter:05d}"
            self._clients.add(websocket)
            self._client_ids[websocket] = client_id

        session_id = None

        # P3.3 — cancel event for this connection. Lets request_cancel() /
        # stop() interrupt the recv loop below mid-frame instead of parking on
        # the websocket iterator. Deregistered in the finally block below.
        cancel_event = threading.Event()
        with self._clients_lock:
            self._client_cancels[websocket] = cancel_event

        try:
            logger.info("Client connected: %s", client_id)

            # Notify callback
            if self._on_client_connect:
                try:
                    self._on_client_connect(client_id)
                except Exception as e:
                    logger.error("Connect callback error: %s", e)

            # Origin validation (DNS rebinding protection)
            origin = ""
            try:
                origin = websocket.request.headers.get("Origin", "")
            except AttributeError:
                pass  # Older websockets versions may not expose request
            deploy_mode = self._deploy_config.mode if self._deploy_config else "local"
            if not validate_origin(origin, deploy_mode=deploy_mode):
                logger.warning("Rejected connection from origin: %s", origin)
                websocket.close(4003, "Origin not allowed")
                return

            # Authentication handshake (if key is configured or studio mode requires it)
            auth_key = get_auth_key()
            auth_required = auth_key is not None or (
                self._deploy_config and self._deploy_config.auth_required
            )

            if auth_required:
                # Tell client auth is required
                websocket.send(_to_json_str({
                    "type": AUTH_REQUIRED_TYPE,
                    "message": "Authentication required",
                    "protocol_version": PROTOCOL_VERSION,
                }))

                # Wait for auth message
                try:
                    auth_msg = json.loads(next(iter([websocket.recv()])))
                    token = auth_msg.get("payload", {}).get("key", "")

                    # Validate against shared key (legacy) or user directory
                    auth_ok = False
                    if auth_key is not None and authenticate(token, auth_key):
                        auth_ok = True
                    elif self._user_directory and lookup_user_by_key(token, self._user_directory):
                        auth_ok = True

                    if auth_msg.get("type") != AUTH_COMMAND_TYPE or not auth_ok:
                        websocket.send(_to_json_str({
                            "type": "auth_failed",
                            "success": False,
                            "error": "Invalid API key",
                            "protocol_version": PROTOCOL_VERSION,
                        }))
                        logger.warning("Auth failed for client %s", client_id)
                        # Audit auth failure
                        try:
                            audit_log().log(
                                operation="auth_failed",
                                message=f"Authentication failed for client {client_id}",
                                level=AuditLevel.WARNING,
                                category=AuditCategory.SYSTEM,
                            )
                        except Exception:
                            pass
                        return
                except (json.JSONDecodeError, StopIteration):
                    websocket.send(_to_json_str({
                        "type": "auth_failed",
                        "success": False,
                        "error": "Expected authenticate command",
                        "protocol_version": PROTOCOL_VERSION,
                    }))
                    return

                # Create user session if in studio mode
                if self._session_manager and self._user_directory:
                    user_info = lookup_user_by_key(token, self._user_directory)
                    if user_info:
                        user_session = self._session_manager.create_session(
                            user_id=user_info["id"],
                            role=Role(user_info.get("role", self._deploy_config.default_role)),
                            client_id=client_id,
                            display_name=user_info.get("name", user_info["id"]),
                        )
                        self._handler.set_user_id(user_info["id"])
                        logger.info(
                            "User session created: %s (role=%s)",
                            user_info["id"], user_info.get("role", "artist"),
                        )

                websocket.send(_to_json_str({
                    "type": "auth_success",
                    "success": True,
                    "protocol_version": PROTOCOL_VERSION,
                }))
                logger.info("Client authenticated: %s", client_id)

            # P3.3 — cancel-aware recv loop. Replaces ``for message in websocket:``
            # which parked on the websocket iterator and could not be
            # interrupted mid-frame. iter_messages polls recv with a bounded
            # timeout and re-checks cancel_event each tick. Behavior is
            # identical to the plain iterator when no cancel fires.
            for message in iter_messages(websocket, cancel_event):
                # Lazy session: create on first real command, not on connect
                try:
                    raw_command = json.loads(message)
                    farm_message = (isinstance(raw_command, dict)
                                    and raw_command.get("type") in FARM_CONTROL_COMMANDS | FARM_READ_COMMANDS)
                except (ValueError, TypeError):
                    farm_message = False
                if session_id is None and not farm_message:
                    with self._clients_lock:
                        # Double-check under lock to prevent race
                        if websocket not in self._client_sessions:
                            bridge = get_bridge()
                            session_id = bridge.start_session(client_id)
                            self._client_sessions[websocket] = session_id
                        else:
                            session_id = self._client_sessions[websocket]
                    self._handler.set_session_id(session_id)

                self._handle_message(websocket, message, client_id)

        except websockets.exceptions.ConnectionClosedOK:
            pass
        except websockets.exceptions.ConnectionClosedError:
            pass
        except Exception as e:
            logger.error("Error handling client: %s", e)
        finally:
            # P3.3 — deregister the cancel event for this connection.
            with self._clients_lock:
                self._client_cancels.pop(websocket, None)
            # Cleanup under lock (guaranteed even if bridge.start_session fails)
            with self._clients_lock:
                session_id = self._client_sessions.pop(websocket, None)
                self._clients.discard(websocket)
                self._client_ids.pop(websocket, None)
                self.__dict__.get("_preflight_holders", {}).pop(client_id, None)

            # Remove user session (studio mode)
            if self._session_manager:
                self._session_manager.remove_by_client(client_id)

            # End session
            session_had_activity = False
            session_summary_text = ""
            if session_id:
                try:
                    bridge = get_bridge()
                    ended = bridge.get_session(session_id)  # capture before pop
                    if ended:
                        session_had_activity = (
                            ended.commands_executed > 0 or bool(ended.nodes_created)
                        )
                    summary = bridge.end_session(session_id)
                    if summary:
                        session_summary_text = summary
                        logger.info("Session summary:\n%s", summary)
                except Exception as e:
                    logger.error("End session error: %s", e)

            # Living Memory: the session-end record. This thread only queues it
            # (mcp/session.py, schedule_session_end) and goes on: for the
            # record it makes no hou.* call, does no file work and does not
            # wait on Houdini's main thread. The session-end recorder reads the
            # scene on the main thread, then on its own thread suspends the
            # scene's pending agent tasks, adds "Session ended (client: ...)"
            # to its EXISTING claude/agent.usd, and appends the summary of a
            # session that did something to its EXISTING claude/memory.md (an
            # empty session writes no '### Session End' stub, Mile 1 / C-2). A
            # disconnect creates no claude/ folder or seed file, so $JOB is not
            # read. Without hdefereval (a headless server in hython) nothing is
            # recorded: the rule /mcp session ends already follow.
            #
            # Not moved: bridge.end_session above. With SYNAPSE_AUTO_MEMORY=1
            # and a session that ran a command, it writes the session summary
            # row to the memory store from THIS thread (SynapseMemory.add is
            # @_on_memory_main: run_on_main, label "memory:add", up to 10 s
            # once posted -- run_on_main's default, server/main_thread.py
            # _DEFAULT_TIMEOUT -- a timeout counted by the stall detector). If
            # that write times out or raises, end_session raises,
            # session_summary_text stays empty, and the memory.md summary below
            # is lost as well; a native (Rust) panic in it is logged by
            # end_session instead, and the summary is kept.
            # tests/test_ws_disconnect_session_end.py pins the wait and the
            # loss. The GUI's hwebserver /synapse disconnect makes the same
            # end_session write from the coroutine Houdini runs on its asyncio
            # loop (server/hwebserver_adapter.py).
            #
            # Only this server records disconnects. The package starts it only
            # when the hwebserver adapter cannot load (server/start_hwebserver.py);
            # the GUI's hwebserver /synapse endpoint (server/hwebserver_adapter.py)
            # writes no session-end record.
            if session_id:
                try:
                    schedule_session_end(
                        [client_id], caller=WEBSOCKET_CLIENT,
                        memory_text=session_summary_text if session_had_activity else "",
                    )
                except Exception as e:
                    logger.warning("Living Memory disconnect hook error: %s", e)

            if self._rate_limiter:
                self._rate_limiter.remove_client(client_id)

            logger.info("Client disconnected: %s", client_id)

            # Notify callback
            if self._on_client_disconnect:
                try:
                    self._on_client_disconnect(client_id)
                except Exception as e:
                    logger.error("Disconnect callback error: %s", e)

    def _handle_message(self, websocket, message: str, client_id: str):
        """Handle an incoming message (sync)."""
        command = None  # set once parsed, so an error reply can carry its id
        try:
            # Fast-path: detect heartbeat from raw bytes before full JSON parse
            # Saves ~0.5ms per heartbeat by avoiding SynapseCommand construction
            if '"heartbeat"' in message[:80]:
                try:
                    raw = json.loads(message)
                    if raw.get("type") == "heartbeat":
                        websocket.send(_to_json_str({
                            "id": raw.get("id", ""),
                            "success": True,
                            "data": {"pong": True},
                            "sequence": raw.get("sequence", 0),
                            "protocol_version": PROTOCOL_VERSION,
                        }))
                        return
                except (json.JSONDecodeError, KeyError):
                    pass  # Fall through to normal parsing

            # Parse command
            command = SynapseCommand.from_json(message)

            if command.type in ("ping", "get_health"):
                response = self._handler.handle(command)
                websocket.send(response.to_json())
                return

            if is_rbac_enabled():
                manager = self._session_manager
                user_session = manager.get_by_client(client_id) if manager is not None else None
                role = user_session.role if user_session is not None else None
                refusal = rbac_refusal(role, command.type, command.payload)
                if refusal is not None:
                    websocket.send(SynapseResponse(
                        id=command.id,
                        success=False,
                        error=refusal,
                        data={"outcome": _outcome("policy.rbac", refusal).to_dict()},
                        sequence=command.sequence,
                    ).to_json())
                    return
                if user_session is not None:
                    manager.touch(user_session.session_id)

            if is_kill_switch(command.type):
                # A halt or stop from a caller with no role is open by design;
                # record the peer and the time (local mode included).
                manager = self._session_manager
                user_session = manager.get_by_client(client_id) if manager is not None else None
                record_roleless_kill_switch(
                    command.type, user_session.role if user_session is not None else None,
                    _websocket_peer(websocket), "websocket")

            # BP12 item 12: SYNAPSE_MCP_READ_ONLY fences external clients to the
            # tools that are read-only under both gating sets. A command that is
            # not a tool (authenticate, heartbeat, ping ...) passes.
            refusal = _read_only_refusal_for_command(command.type)
            if refusal:
                websocket.send(SynapseResponse(
                    id=command.id,
                    success=False,
                    error=refusal,
                    data={"read_only_mode": True},
                    sequence=command.sequence,
                ).to_json())
                return

            # Read-only commands bypass resilience AND latency tracking —
            # they're cheap reads that can't cause cascading failures
            if command.type in _READ_ONLY_COMMANDS or command.type == "farm_cancel":
                if command.type == "farm_cancel":
                    from synapse.panel.bridge_adapter import execute_farm_control
                    response = execute_farm_control("synapse_farm_cancel", self._handler, command)
                else:
                    response = self._handler.handle(command)
                if self._circuit_breaker and response.success:
                    self._circuit_breaker.record_success()
                _preflight_note_for(self, client_id, response)
                websocket.send(response.to_json())
                return

            # Check resilience (if enabled)
            if self._enable_resilience:
                # Rate limiting
                allowed, info = self._rate_limiter.acquire(client_id)
                if not allowed:
                    busy = SynapseResponse(
                        id=command.id,
                        success=False,
                        error=f"Synapse is handling a lot of requests right now — try again in a moment ({info.get('reason')})",
                        data={"retry_after": info.get("retry_after", 1.0)},
                        sequence=command.sequence
                    )
                    _preflight_note_for(self, client_id, busy)
                    websocket.send(busy.to_json())
                    return

                # Circuit breaker
                can_exec, cb_info = self._circuit_breaker.can_execute()
                if not can_exec:
                    paused = SynapseResponse(
                        id=command.id,
                        success=False,
                        error=f"Synapse paused commands temporarily to recover from errors — it'll resume shortly ({cb_info.get('reason')})",
                        data={"retry_after": cb_info.get("retry_after", 30.0)},
                        sequence=command.sequence
                    )
                    _preflight_note_for(self, client_id, paused)
                    websocket.send(paused.to_json())
                    return

                # Backpressure
                if not self._backpressure.should_accept():
                    loaded = SynapseResponse(
                        id=command.id,
                        success=False,
                        error=f"Synapse is under heavy load right now (level: {self._backpressure.level.value}) — try again shortly",
                        data={"retry_after": 2.0},
                        sequence=command.sequence
                    )
                    _preflight_note_for(self, client_id, loaded)
                    websocket.send(loaded.to_json())
                    return

            # Fast-fail if main thread is persistently unresponsive —
            # prevents 30s blocking per command during stall cascades.
            # H3: while stalled, one bounded (<=2s) probe first — success
            # resets the stall counter and the command proceeds, so recovery
            # no longer depends on incidental read-only traffic.
            # Registry-only reads are EXEMPT (crucible F2): a bounded render
            # saturating the main thread is exactly when {"poll": token} and
            # render_farm_status must keep answering — neither touches the
            # main thread, so the stall gate must not eat them.
            _stall_exempt = (
                command.type in FARM_CONTROL_COMMANDS
                or command.type == "render_farm_status"
                or (command.type == "render"
                    and isinstance(command.payload, dict)
                    and bool(command.payload.get("poll")))
            )
            try:
                from synapse.server.main_thread import (
                    is_main_thread_stalled,
                    probe_main_thread,
                    stall_state,
                )
                if (not _stall_exempt) and is_main_thread_stalled() \
                        and not probe_main_thread():
                    if self._circuit_breaker:
                        self._circuit_breaker.record_failure()
                    n = stall_state()["consecutive_timeouts"]
                    stalled = SynapseResponse(
                        id=command.id,
                        success=False,
                        error=(
                            f"Houdini's main thread is unresponsive ({n} consecutive "
                            "timeouts) — a heavy cook, render, or another MCP client "
                            "may be saturating it, or a Houdini message may be waiting "
                            "for an answer on screen; commands will resume when it recovers"
                        ),
                        data={"retry_after": 5.0},
                        sequence=command.sequence,
                    )
                    _preflight_note_for(self, client_id, stalled)
                    websocket.send(stalled.to_json())
                    return
            except ImportError:
                pass

            # Level 1, R-5: the preflight gate, last before dispatch. Before this connection's
            # first change, and again after a retryable or unrecoverable outcome, one 250 ms hop
            # checks that Houdini can take a change, and the stdio bridge's SYNAPSE version is
            # compared with Houdini's. A refused change is never sent. Reads and stops pass.
            refused = _preflight_refusal_for(self, client_id, command)
            if refused is not None:
                websocket.send(SynapseResponse(
                    id=command.id,
                    success=False,
                    error=refused["message"],
                    data={"outcome": refused},
                    sequence=command.sequence,
                ).to_json())
                return

            # Process command with latency tracking
            t0 = time.monotonic()
            if command.type in FARM_CONTROL_COMMANDS:
                from synapse.panel.bridge_adapter import execute_farm_control
                response = execute_farm_control("synapse_" + command.type, self._handler, command)
            else:
                response = self._handler.handle(command)
            elapsed = time.monotonic() - t0
            self._avg_latency = (
                self._latency_alpha * elapsed
                + (1 - self._latency_alpha) * self._avg_latency
            )

            # Record success for circuit breaker — failures are only
            # recorded in the except block for actual service errors
            # (not user errors like "Node not found")
            if self._circuit_breaker and response.success:
                self._circuit_breaker.record_success()

            _preflight_note_for(self, client_id, response)
            # Send response
            websocket.send(response.to_json())

        except json.JSONDecodeError as e:
            websocket.send(SynapseResponse(
                id="unknown",
                success=False,
                error=f"Couldn't parse the incoming message as JSON — check the message format ({e})",
                data={"outcome": _outcome("request.invalid", str(e)).to_dict()},
            ).to_json())
        except Exception as e:
            # BRAINSTEM-5: a main-thread timeout means the call may STILL be
            # running. That is an unknown outcome, not a definite failure: say
            # so and tell the model to check the scene. A read changes nothing,
            # so a read that timed out stays retryable. Resolved from the LIVE
            # main_thread module, as run_on_main does, so a reload cannot split
            # the class identity.
            from .main_thread import MainThreadTimeout as _LiveMainThreadTimeout
            if isinstance(e, _LiveMainThreadTimeout):
                if self._circuit_breaker:
                    self._circuit_breaker.record_failure()
                code = ("transport.read_retry"
                        if getattr(command, "type", "") in _READ_ONLY_COMMANDS
                        else "transport.timeout")
                websocket.send(SynapseResponse(
                    id=getattr(command, "id", None) or "unknown",
                    success=False,
                    error=str(e),
                    data={"outcome": _outcome(code, str(e)).to_dict()},
                ).to_json())
                return
            # Notify circuit breaker on handler exceptions (service errors).
            # MainThreadTimeout was answered above; this keeps the existing
            # treatment of any OTHER error whose text blames the main thread
            # (e.g. a RuntimeError from a nested marshal) as infrastructure.
            is_timeout = (
                isinstance(e, RuntimeError)
                and "main thread" in str(e).lower()
            )
            if self._circuit_breaker and (is_service_error(e) or is_timeout):
                self._circuit_breaker.record_failure()
            # H-3: reply under the request's own id. A client matches replies
            # by id; "unknown" is discarded and the caller waits out its whole
            # timeout instead of seeing this error.
            websocket.send(SynapseResponse(
                id=getattr(command, "id", None) or "unknown",
                success=False,
                error=str(e),
                data={"outcome": _outcome("tool.internal", str(e)).to_dict()},
            ).to_json())

    def _on_freeze(self, duration: float):
        """Called when main thread freeze is detected (informational only)."""
        logger.warning("Main thread frozen for %.1fs (logged, not blocking)", duration)

    def _on_recover(self):
        """Called when main thread recovers from freeze."""
        logger.info("Main thread recovered")
        # Reset the circuit breaker so commands flow again
        if self._circuit_breaker:
            self._circuit_breaker.reset()

    def heartbeat(self):
        """
        Call from main thread to signal responsiveness.
        Should be called by QTimer in the panel.
        """
        if self._watchdog:
            self._watchdog.heartbeat()

        # Update backpressure
        if self._backpressure and self._circuit_breaker:
            self._backpressure.evaluate(
                queue_size=self._command_queue.size(),
                avg_latency=self._avg_latency,
                circuit_state=self._circuit_breaker.state.value
            )

    def get_health(self) -> Dict:
        """Get system health status."""
        if self._health_monitor:
            return self._health_monitor.to_dict()
        return {
            "healthy": self._running,
            "level": "healthy" if self._running else "unhealthy",
            "message": "Running" if self._running else "Stopped"
        }

    def on_client_connect(self, callback: Callable):
        """Register callback for client connections."""
        self._on_client_connect = callback

    def on_client_disconnect(self, callback: Callable):
        """Register callback for client disconnections."""
        self._on_client_disconnect = callback


# Backwards compatibility
NexusServer = SynapseServer
